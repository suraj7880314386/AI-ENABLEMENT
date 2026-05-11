# dashboard.py
# Suraj Singh | Bennett University | TCI Internship Task 2
#
# Streamlit UI — run with: streamlit run dashboard.py
#
# Gives you a browser interface to:
#   - load invoices (sample data or upload your own)
#   - see which ones are overdue and what stage they'd get
#   - run the agent and read the generated emails inline
#   - check the audit log from past runs

import os
import sys
import sqlite3
import pandas as pd
import streamlit as st
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from agent.credit_agent import (
    get_tone_stage,
    generate_email,
    generate_escalation_record,
    send_email_dryrun,
    log_email,
    init_audit_db,
    TONE_MATRIX,
)

st.set_page_config(
    page_title="TCI Credit Follow-Up Agent",
    page_icon="💳",
    layout="wide",
    initial_sidebar_state="expanded"
)

init_audit_db()

# ── sidebar ───────────────────────────────────────────────────────────────────

with st.sidebar:
    st.markdown("## Controls")

    dry_run = st.toggle("Dry-Run Mode (no real emails)", value=True)
    if dry_run:
        st.success("Safe mode on — emails will only be simulated")
    else:
        st.error("Live mode — emails WILL be sent if you run the agent")

    st.markdown("---")
    st.markdown("### Escalation Stages")
    for stage, info in TONE_MATRIX.items():
        st.markdown(f"**Stage {stage}** — {info['label']}")
        st.caption(info["trigger"])
    st.markdown("**Escalate** — 30+ days → no email, flagged for legal")

# ── header ────────────────────────────────────────────────────────────────────

st.title("💳 Finance Credit Follow-Up Agent")
st.markdown("*TCI AI Enablement Internship — Task 2 · Suraj Singh · Bennett University*")
st.divider()

# ── load data ─────────────────────────────────────────────────────────────────

col1, col2 = st.columns([2, 1])

with col1:
    st.subheader("Load Invoices")
    src = st.radio("Source", ["Use sample data", "Upload CSV / Excel"], horizontal=True)

    if src == "Upload CSV / Excel":
        uploaded = st.file_uploader("Upload your file", type=["csv", "xlsx"])
        if uploaded:
            df = pd.read_csv(uploaded) if uploaded.name.endswith(".csv") else pd.read_excel(uploaded)
            st.session_state["df"] = df
    else:
        df = pd.read_csv("data/sample_invoices.csv")
        df["due_date"]     = pd.to_datetime(df["due_date"]).dt.date
        df["days_overdue"] = df["due_date"].apply(lambda d: max(0, (date.today() - d).days))
        st.session_state["df"] = df
        st.info("Loaded sample_invoices.csv — 7 records spread across all tone stages")

with col2:
    if "df" in st.session_state:
        df = st.session_state["df"]
        if "days_overdue" not in df.columns:
            df["due_date"]     = pd.to_datetime(df["due_date"]).dt.date
            df["days_overdue"] = df["due_date"].apply(lambda d: max(0, (date.today() - d).days))

        overdue = df[df["days_overdue"] > 0]
        st.metric("Total Records",       len(df))
        st.metric("Overdue",             len(overdue))
        st.metric("30+ Days (Escalate)", len(df[df["days_overdue"] > 30]))

# ── invoice table ─────────────────────────────────────────────────────────────

if "df" in st.session_state:
    df = st.session_state["df"]
    if "days_overdue" not in df.columns:
        df["due_date"]     = pd.to_datetime(df["due_date"]).dt.date
        df["days_overdue"] = df["due_date"].apply(lambda d: max(0, (date.today() - d).days))

    st.subheader("Invoice Queue")

    def stage_label(days):
        s = get_tone_stage(days, 0)
        return "ESCALATE — 30+ days" if s is None else f"Stage {s}: {TONE_MATRIX[s]['label']}"

    display = df.copy()
    display["Recommended Action"] = display["days_overdue"].apply(stage_label)
    display["amount_due"]         = display["amount_due"].apply(lambda x: f"Rs.{x:,.0f}")

    st.dataframe(
        display[["invoice_no", "client_name", "amount_due", "due_date", "days_overdue", "follow_up_count", "Recommended Action"]],
        use_container_width=True
    )

    st.divider()

    # ── run ───────────────────────────────────────────────────────────────────

    st.subheader("Run Agent")

    ca, cb, cc = st.columns(3)
    with ca:
        run_all = st.button("Process All Overdue", type="primary", use_container_width=True)
    with cb:
        selected = st.selectbox("Or pick one:", ["—"] + list(df["invoice_no"]))
    with cc:
        run_one = st.button("Process Selected", use_container_width=True)

    if run_all or (run_one and selected != "—"):
        records = df[df["days_overdue"] > 0].to_dict(orient="records")
        if run_one and selected != "—":
            records = [r for r in records if r["invoice_no"] == selected]

        if not records:
            st.warning("No overdue invoices to process.")
        else:
            bar     = st.progress(0)
            results = []

            for i, rec in enumerate(records):
                days  = int(rec["days_overdue"])
                stage = get_tone_stage(days, rec["follow_up_count"])

                with st.spinner(f"Generating email for {rec['invoice_no']}..."):
                    try:
                        if stage is None:
                            email  = generate_escalation_record(rec)
                            status = "ESCALATED"
                        else:
                            email  = generate_email(rec, stage)
                            status = send_email_dryrun(rec["contact_email"], email, dry_run=dry_run)

                        log_email(rec, email, status)
                        results.append({"rec": rec, "email": email, "status": status})
                    except Exception as e:
                        st.error(f"Error on {rec['invoice_no']}: {e}")

                bar.progress((i + 1) / len(records))

            st.success(f"Done — {len(results)} invoice(s) processed")

            for r in results:
                rec, email, status = r["rec"], r["email"], r["status"]
                icons = {"DRY_RUN": "✉️", "SENT": "✅", "ESCALATED": "🚨", "ERROR": "❌"}
                icon  = icons.get(status, "?")

                with st.expander(f"{icon}  {rec['invoice_no']} — {rec['client_name']} — {email.tone_label}"):
                    st.markdown(f"**Subject:** {email.subject}")
                    st.markdown(f"**Tone:** Stage {email.tone_stage} — *{email.tone_label}*")
                    st.markdown(f"**Days overdue:** {rec['days_overdue']}")
                    st.markdown(f"**Status:** `{status}`")
                    st.text_area("Email body", value=email.body, height=220, key=f"body_{rec['invoice_no']}")

# ── audit log ─────────────────────────────────────────────────────────────────

st.divider()
st.subheader("Audit Log")

try:
    conn  = sqlite3.connect("logs/audit.db")
    audit = pd.read_sql("SELECT * FROM email_audit ORDER BY timestamp DESC LIMIT 50", conn)
    conn.close()
    if not audit.empty:
        st.dataframe(
            audit[["timestamp", "invoice_no", "client_name", "amount_due", "days_overdue", "tone_label", "send_status", "escalated"]],
            use_container_width=True
        )
    else:
        st.info("Nothing logged yet — run the agent above and it'll show up here.")
except Exception:
    st.info("Audit log appears here after the first run.")

st.caption("Finance Credit Follow-Up Agent · Suraj Singh · TCI AI Enablement Internship 2026")
