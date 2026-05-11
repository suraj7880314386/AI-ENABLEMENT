# main.py
# Suraj Singh | Bennett University | TCI Internship Task 2
#
# CLI runner — this is the entry point when you're not using the dashboard.
# Reads the invoice file, processes each overdue record, and prints a summary.
#
# Usage:
#   python main.py --data data/sample_invoices.csv          (dry-run, safe)
#   python main.py --data data/sample_invoices.csv --live   (actually sends)

import os
import sys
import json
import argparse
import pandas as pd
from datetime import datetime, date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from agent.credit_agent import (
    get_tone_stage,
    generate_email,
    generate_escalation_record,
    send_email_dryrun,
    log_email,
    init_audit_db,
    logger,
)


def load_records(filepath: str) -> list[dict]:
    # Loads the invoice file and figures out which ones are actually overdue.
    # Also validates that all the required columns are present — better to
    # fail here with a clear error than halfway through processing.
    if filepath.endswith(".csv"):
        df = pd.read_csv(filepath)
    elif filepath.endswith((".xlsx", ".xls")):
        df = pd.read_excel(filepath)
    else:
        raise ValueError("Only CSV or Excel files supported.")

    required = {"invoice_no", "client_name", "amount_due", "due_date", "contact_email", "follow_up_count"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Your file is missing these columns: {missing}")

    today = date.today()
    df["due_date"] = pd.to_datetime(df["due_date"]).dt.date
    df["days_overdue"] = df["due_date"].apply(lambda d: max(0, (today - d).days))

    overdue = df[df["days_overdue"] > 0].copy()
    logger.info(f"Loaded {len(df)} records — {len(overdue)} are overdue")
    return overdue.to_dict(orient="records")


def process_records(records: list[dict], dry_run: bool = True) -> list[dict]:
    # Main loop. For each overdue invoice:
    #   1. work out what tone stage it gets
    #   2. either generate an email or create an escalation flag
    #   3. send or simulate send
    #   4. log to audit DB and save email to file
    results = []

    for rec in records:
        invoice = rec["invoice_no"]
        client  = rec["client_name"]
        days    = int(rec["days_overdue"])

        logger.info(f"Processing {invoice} | {client} | {days}d overdue")

        stage = get_tone_stage(days, rec["follow_up_count"])

        try:
            if stage is None:
                # 30+ days — flag it, don't email
                email  = generate_escalation_record(rec)
                status = "ESCALATED"
                logger.warning(f"[ESCALATED] {invoice} — needs manual review")
            else:
                email  = generate_email(rec, stage)
                status = send_email_dryrun(rec["contact_email"], email, dry_run=dry_run)

            log_email(rec, email, status)

            # save the email text to a file so you can read it after the run
            os.makedirs("logs/emails", exist_ok=True)
            fname = f"logs/emails/{invoice.replace('/', '-')}.txt"
            with open(fname, "w") as f:
                f.write(f"TO         : {rec['contact_email']}\n")
                f.write(f"SUBJECT    : {email.subject}\n")
                f.write(f"TONE       : {email.tone_label} (Stage {email.tone_stage})\n")
                f.write(f"STATUS     : {status}\n")
                f.write(f"GENERATED  : {datetime.now().isoformat()}\n")
                f.write("-" * 55 + "\n\n")
                f.write(email.body)

            results.append({
                "invoice_no"  : invoice,
                "client_name" : client,
                "days_overdue": days,
                "tone_stage"  : email.tone_stage,
                "tone_label"  : email.tone_label,
                "subject"     : email.subject,
                "send_status" : status,
                "escalated"   : email.escalated,
            })

        except Exception as e:
            logger.error(f"Failed on {invoice}: {e}")
            results.append({
                "invoice_no"  : invoice,
                "client_name" : client,
                "days_overdue": days,
                "send_status" : "ERROR",
                "error"       : str(e),
            })

    return results


def print_summary(results: list[dict]):
    print("\n" + "=" * 60)
    print("  FINANCE CREDIT FOLLOW-UP AGENT — RUN SUMMARY")
    print("=" * 60)

    sent      = [r for r in results if r["send_status"] in ("SENT", "DRY_RUN")]
    escalated = [r for r in results if r.get("escalated")]
    errors    = [r for r in results if r["send_status"] == "ERROR"]

    print(f"  Total    : {len(results)}")
    print(f"  Emails   : {len(sent)}")
    print(f"  Escalated: {len(escalated)}")
    print(f"  Errors   : {len(errors)}")
    print("-" * 60)

    status_icons = {
        "DRY_RUN"  : "[DRY-RUN]  ",
        "SENT"     : "[SENT]     ",
        "ESCALATED": "[ESCALATED]",
        "ERROR"    : "[ERROR]    ",
    }
    for r in results:
        icon = status_icons.get(r["send_status"], "[?]")
        print(f"  {icon}  {r['invoice_no']:<18} {r['client_name']:<20} {r.get('days_overdue', 0)}d")

    print("=" * 60)
    print("  Audit log   -> logs/audit.db")
    print("  Email files -> logs/emails/")
    print("=" * 60 + "\n")


def main():
    parser = argparse.ArgumentParser(description="Finance Credit Follow-Up Email Agent")
    parser.add_argument("--data",   default="data/sample_invoices.csv", help="path to invoice CSV or Excel file")
    parser.add_argument("--dry-run",action="store_true", default=True,  help="simulate sending — no real emails (default)")
    parser.add_argument("--live",   action="store_true",                 help="actually send emails via SMTP")
    parser.add_argument("--output", default="logs/run_results.json",    help="where to save JSON results")
    args = parser.parse_args()

    dry_run = not args.live

    if not dry_run:
        confirm = input("\n  WARNING: --live mode will send real emails.\n  Type YES to continue: ")
        if confirm.strip() != "YES":
            print("  Cancelled.\n")
            sys.exit(0)

    print(f"\n  Finance Credit Follow-Up Agent")
    print(f"  Mode  : {'DRY-RUN — safe, no real emails' if dry_run else 'LIVE — real emails going out'}")
    print(f"  Data  : {args.data}")
    print(f"  Model : gemini-1.5-flash\n")

    init_audit_db()

    try:
        records = load_records(args.data)
    except Exception as e:
        print(f"\n  Couldn't load data: {e}\n")
        sys.exit(1)

    if not records:
        print("  No overdue invoices found — nothing to do.\n")
        return

    results = process_records(records, dry_run=dry_run)
    print_summary(results)

    os.makedirs(os.path.dirname(args.output), exist_ok=True)
    with open(args.output, "w") as f:
        json.dump(results, f, indent=2, default=str)
    print(f"  Full results saved to {args.output}\n")


if __name__ == "__main__":
    main()
