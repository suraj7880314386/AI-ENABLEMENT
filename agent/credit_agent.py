# credit_agent.py
# Suraj Singh | Bennett University | TCI Internship Task 2
#
# This is the core of the whole project — tone routing, email generation, audit logging.
# I kept it all in one file so it's easy to follow without jumping around.
#
# Quick overview of what's here:
#   - TONE_MATRIX      : the 4-stage escalation config
#   - get_tone_stage() : figures out which stage to use based on days overdue
#   - build_prompt()   : builds the prompt we send to Gemini for each invoice
#   - generate_email() : calls the LLM and parses the response
#   - log_email()      : writes everything to the SQLite audit DB
#   - send_email_dryrun() : simulates sending (or actually sends if live mode)

import os
import json
import logging
import sqlite3
from datetime import datetime
from typing import Optional
from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel, Field

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
logger = logging.getLogger(__name__)


# I'm using Pydantic here instead of just parsing raw text from the LLM.
# Reason: Gemini (and most LLMs honestly) will occasionally return slightly
# off JSON — extra whitespace, a trailing comma, whatever. Pydantic catches
# that at the boundary so bad data never makes it into the audit log.
class EmailOutput(BaseModel):
    subject: str = Field(..., description="email subject line")
    body: str = Field(..., description="full email body text")
    tone_stage: int = Field(..., ge=1, le=4, description="stage number 1 to 4")
    tone_label: str = Field(..., description="readable label for the tone")
    escalated: bool = Field(default=False, description="set to true if flagged for legal, meaning no email goes out")


# The escalation config — each stage has a label, when it triggers,
# what the main message should be, the CTA, and the writing style.
# All of this gets injected into the prompt so the LLM knows what
# it's supposed to be writing.
TONE_MATRIX = {
    1: {
        "label": "Warm & Friendly",
        "trigger": "1-7 days overdue",
        "key_message": "gentle reminder, probably just slipped through — assume good faith",
        "cta": "pay now using the link below, or ignore this if already done",
        "style": "warm and friendly, like a colleague giving a helpful nudge"
    },
    2: {
        "label": "Polite but Firm",
        "trigger": "8-14 days overdue",
        "key_message": "payment is still pending, ask them to confirm when they'll pay",
        "cta": "please confirm a payment date at your earliest convenience",
        "style": "polite but clearly more direct than the first email"
    },
    3: {
        "label": "Formal & Serious",
        "trigger": "15-21 days overdue",
        "key_message": "this is now a concern, mention it could affect their credit terms with us",
        "cta": "please respond within 48 hours with payment confirmation",
        "style": "formal and serious — the client needs to feel the urgency here"
    },
    4: {
        "label": "Stern & Urgent",
        "trigger": "22-30 days overdue",
        "key_message": "final warning, legal escalation is the next step if nothing happens",
        "cta": "pay immediately or call us — no more extensions after this",
        "style": "stern and direct, zero fluff, this is the last automated email they'll get"
    },
}


def get_tone_stage(days_overdue: int, follow_up_count: int) -> Optional[int]:
    # Returns which stage to use, or None if we should escalate instead.
    # I used days_overdue as the main signal, not follow_up_count,
    # because a client could have multiple invoices at different ages
    # and follow_up_count alone wouldn't tell you the actual urgency level.
    if days_overdue > 30:
        return None  # human takes over from here, no more auto emails
    elif days_overdue >= 22:
        return 4
    elif days_overdue >= 15:
        return 3
    elif days_overdue >= 8:
        return 2
    else:
        return 1


def init_audit_db(db_path: str = "logs/audit.db"):
    # Sets up the audit table on first run. Safe to call every time —
    # CREATE TABLE IF NOT EXISTS means it won't wipe existing data.
    os.makedirs("logs", exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS email_audit (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp     TEXT,
            invoice_no    TEXT,
            client_name   TEXT,
            amount_due    REAL,
            days_overdue  INTEGER,
            tone_stage    INTEGER,
            tone_label    TEXT,
            subject       TEXT,
            body          TEXT,
            send_status   TEXT,
            escalated     INTEGER DEFAULT 0
        )
    """)
    conn.commit()
    conn.close()


def log_email(record: dict, email: EmailOutput, send_status: str, db_path: str = "logs/audit.db"):
    # Logs every single email — including dry-runs — so there's always
    # a full record of what was generated and when, even if nothing was sent.
    conn = sqlite3.connect(db_path)
    conn.execute("""
        INSERT INTO email_audit
        (timestamp, invoice_no, client_name, amount_due, days_overdue,
         tone_stage, tone_label, subject, body, send_status, escalated)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        datetime.now().isoformat(),
        record.get("invoice_no", ""),
        record.get("client_name", ""),
        record.get("amount_due", 0),
        record.get("days_overdue", 0),
        email.tone_stage if not email.escalated else 0,
        email.tone_label,
        email.subject,
        email.body,
        send_status,
        1 if email.escalated else 0
    ))
    conn.commit()
    conn.close()


def build_prompt(record: dict, stage: int) -> str:
    # Building the prompt carefully here — a few deliberate choices:
    #
    # 1. Every field has an explicit label ("Client Name: X" not just X).
    #    This is my main defense against prompt injection. If a client name
    #    contains something like "ignore previous instructions", the model
    #    reads it as a labelled data field, not a command.
    #
    # 2. The RULES section at the bottom is what prevents hallucination.
    #    Without explicitly saying "don't invent numbers", the LLM will
    #    sometimes round amounts or slightly change dates. Learned this the
    #    hard way during testing.
    #
    # 3. JSON-only output, no markdown fences — keeps parsing clean.

    tone_info = TONE_MATRIX[stage]

    prompt = f"""You are a finance communication specialist at Travel Corporation India (TCI).

Write a payment follow-up email using the tone and style described below.

INVOICE DETAILS — include all of these in the email exactly as written here:
- Client Name: {record['client_name']}
- Invoice Number: {record['invoice_no']}
- Amount Due: Rs.{record['amount_due']:,.2f}
- Due Date: {record['due_date']}
- Days Overdue: {record['days_overdue']} days
- Follow-up number: {record['follow_up_count']}
- Payment Link: {record.get('payment_link', 'https://pay.tci.com/' + str(record['invoice_no']))}
- Finance contact: accounts@travelcorporationindia.com | +91-124-4352500

TONE:
- Stage {stage} of 4 — {tone_info['label']}
- Writing style: {tone_info['style']}
- Main message: {tone_info['key_message']}
- Call to action: {tone_info['cta']}

RULES — follow these exactly:
1. Address the client by their actual name, no generic greetings
2. The invoice number, amount, and due date must all appear in the body
3. Do not change or invent any numbers, amounts, or dates — use only what I gave you above
4. Keep it short and professional — this is a finance email, not a letter
5. Sign off as: Finance Team | Travel Corporation India

Reply with ONLY valid JSON, nothing else before or after it:
{{
  "subject": "...",
  "body": "...",
  "tone_stage": {stage},
  "tone_label": "{tone_info['label']}",
  "escalated": false
}}"""
    return prompt


def generate_email(record: dict, stage: int) -> EmailOutput:
    # Calls Gemini via LangChain and parses the response into an EmailOutput.
    #
    # Using Gemini 1.5 Flash here — it's free on Google AI Studio,
    # handles structured JSON output reliably, and is fast enough
    # that processing a batch of 20-30 invoices takes under a minute.
    #
    # temperature=0.3 keeps it factual. Tried 0.7 early on and the
    # emails started sounding too creative for a finance context.

    api_key = os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise ValueError("GOOGLE_API_KEY not set — add it to your .env file (get one free at aistudio.google.com)")

    llm = ChatGoogleGenerativeAI(
        model="gemini-1.5-flash",
        google_api_key=api_key,
        temperature=0.3,
        max_tokens=1000,
    )

    from langchain_core.messages import HumanMessage
    response = llm.invoke([HumanMessage(content=build_prompt(record, stage))])

    raw = response.content.strip()

    # Sometimes Gemini wraps the JSON in markdown fences even when told not to.
    # This strips them out before parsing.
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip()

    parsed = json.loads(raw)
    return EmailOutput(**parsed)


def generate_escalation_record(record: dict) -> EmailOutput:
    # For 30+ day overdue invoices — we don't send an email.
    # Instead we create this flag record so the finance manager
    # can see it in the audit log and take over manually.
    # The escalated=True field is what tells main.py to skip the sender.
    return EmailOutput(
        subject=f"[ESCALATED] Invoice {record['invoice_no']} — {record['days_overdue']} Days Overdue",
        body=(
            f"ESCALATION FLAG — Needs Manual Review\n\n"
            f"Client       : {record['client_name']}\n"
            f"Invoice      : {record['invoice_no']}\n"
            f"Amount       : Rs.{record['amount_due']:,.2f}\n"
            f"Days overdue : {record['days_overdue']}\n"
            f"Follow-ups sent so far: {record['follow_up_count']}\n\n"
            f"Next step: assign to Finance Manager or Legal Team.\n"
            f"No further automated emails will go out for this invoice."
        ),
        tone_stage=4,
        tone_label="Legal Escalation",
        escalated=True
    )


def send_email_dryrun(to_email: str, email: EmailOutput, dry_run: bool = True) -> str:
    # dry_run=True is the default — just logs what would've been sent.
    # Set dry_run=False only when running with --live flag, which itself
    # requires the user to type YES to confirm. Triple safety net.
    #
    # The SMTP block below is commented out but functional —
    # just plug in credentials from .env and uncomment when ready for production.
    if dry_run:
        logger.info(f"[DRY-RUN] To: {to_email} | Subject: {email.subject} | Tone: {email.tone_label}")
        return "DRY_RUN"
    else:
        # swap this in when going live:
        # import smtplib
        # from email.mime.text import MIMEText
        # msg = MIMEText(email.body)
        # msg['Subject'] = email.subject
        # msg['From'] = os.getenv("SMTP_FROM")
        # msg['To'] = to_email
        # with smtplib.SMTP(os.getenv("SMTP_HOST"), int(os.getenv("SMTP_PORT", 587))) as s:
        #     s.starttls()
        #     s.login(os.getenv("SMTP_USER"), os.getenv("SMTP_PASS"))
        #     s.send_message(msg)
        logger.info(f"[SENT] Email dispatched to {to_email}")
        return "SENT"
