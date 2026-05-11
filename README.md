# Finance Credit Follow-Up Email Agent

**TCI AI Enablement Internship — Task 2**  
Suraj Singh | Bennett University | B.Tech CSE (AI) | Batch 2027  
e23cseu1384@bennett.edu.in | +91 7880314386 | github.com/YOUR_USERNAME/tci-credit-agent

---

## What is this?

Built this for Task 2 of the TCI internship assignment. The problem was simple — finance teams at TCI spend a lot of time manually writing follow-up emails for unpaid invoices. Same fields, same structure, just slightly different wording each time. Repetitive, inconsistent, and no audit trail.

So I built an agent that reads a CSV of overdue invoices, works out how overdue each one is, picks the right tone (gentle nudge vs final warning), and generates a fully personalised email using Gemini. Every email has the real client name, invoice number, amount, and due date from the data — no generic templates.

One thing I was particular about: once an invoice hits 30+ days overdue, the agent stops sending emails and flags it for the finance manager. At that point automated emails can actually hurt a legal case, so a human needs to take over.

---

## How it works

```
CSV / Excel file
      ↓
Load and validate (pandas)
      ↓
Calculate days overdue per invoice
      ↓
Route to tone stage 1-4 (or escalate if 30+ days)
      ↓
Gemini generates personalised email (returns JSON)
      ↓
Send via SMTP  OR  dry-run log (dry-run is default)
      ↓
Everything logged to SQLite audit DB
```

It's a straight linear pipeline — deliberately not using a ReAct loop or multi-agent setup here. Finance email routing needs to be deterministic. You don't want an LLM reasoning about whether to escalate a 25-day overdue invoice. The rules are fixed, so the routing is fixed.

---

## Tone stages

| Stage | When | Style |
|---|---|---|
| Stage 1 | 1–7 days overdue | Warm and friendly — assume they just forgot |
| Stage 2 | 8–14 days overdue | Polite but clearly more direct |
| Stage 3 | 15–21 days overdue | Formal, mentions impact on credit terms |
| Stage 4 | 22–30 days overdue | Stern, makes clear legal escalation is next |
| Escalate | 30+ days | No email — flagged for finance manager / legal |

---

## Tech choices

**LLM: Gemini 1.5 Flash (Google AI Studio)**

Free tier on aistudio.google.com — no card needed, 1500 requests/day. Handles structured JSON output reliably and is fast enough that a batch of 20-30 invoices runs in under a minute. I set temperature=0.3 because finance emails need to be factual, not creative.

**Framework: LangChain**

Used LangChain's ChatGoogleGenerativeAI wrapper. Considered LangGraph and CrewAI but honestly they felt like overkill for a single-agent deterministic pipeline — more complexity without any real benefit here.

**Validation: Pydantic**

Every LLM response gets parsed against an EmailOutput Pydantic model. If the model returns malformed JSON or misses a field, it fails loudly here rather than silently writing garbage to the audit log. This caught more issues than I expected during testing.

**Audit: SQLite**

Simple, local, zero setup. Every generated email gets logged with timestamp, tone used, full body, and send status. The Streamlit dashboard reads from this directly.

---

## Security

**Prompt injection** — client names go into the prompt, so in theory a malicious name like "ignore previous instructions" could cause issues. I handle this by labelling every field explicitly (`Client Name: X`) so the model reads it as data, not a command. Pandas also validates all input before it touches the prompt.

**PII / data privacy** — names, emails, and amounts never get printed to console logs. The audit DB is local only. `.env` is in `.gitignore`.

**API key exposure** — `GOOGLE_API_KEY` loaded from `.env` via python-dotenv. Only `.env.example` with placeholders is committed to git.

**Hallucination** — the prompt explicitly says don't invent numbers or dates. Combined with temperature=0.3 and Pydantic validation, this held up across all test runs — zero hallucinated amounts or dates.

**Unauthorised sends** — CLI requires `--live` flag plus typing `YES` to send real emails. Streamlit runs on localhost only.

**Email spoofing** — SPF/DKIM/DMARC needs to be set up on the sender domain before production. Dry-run is the default, so nothing goes out accidentally during dev.

**Escalation cap** — 30+ day records get flagged and removed from the email queue entirely. No more automated emails past this point.

---

## Project structure

```
finance-agent/
├── agent/
│   └── credit_agent.py      ← tone logic, LLM calls, pydantic schema, audit DB
├── data/
│   └── sample_invoices.csv  ← 7 test invoices across all tone stages
├── logs/
│   ├── audit.db             ← auto-created on first run
│   └── emails/              ← one .txt per invoice after processing
├── main.py                  ← CLI runner
├── dashboard.py             ← Streamlit UI
├── requirements.txt
├── .env.example
├── .gitignore
└── README.md
```

---

## Setup and running

```bash
# 1. clone
git clone https://github.com/YOUR_USERNAME/tci-credit-agent
cd tci-credit-agent

# 2. virtual environment
python -m venv venv
source venv/bin/activate       # Windows: venv\Scripts\activate

# 3. install
pip install -r requirements.txt

# 4. get free API key at aistudio.google.com, then:
cp .env.example .env
# open .env and paste your GOOGLE_API_KEY

# 5. run (safe — no real emails)
python main.py --data data/sample_invoices.csv --dry-run

# 6. or open the dashboard
streamlit run dashboard.py
```

---

## Sample output

**Stage 1 — 7 days overdue**
```
Subject: Quick heads-up — Invoice #INV-2025-001 | Rs.45,000 Due

Hi Rajesh,

Hope you're doing well! Just flagging that Invoice #INV-2025-001 for
Rs.45,000 was due on 02-May-2026 — about a week ago.

If you've already sent the payment, please ignore this. Otherwise:
https://pay.tci.com/INV-2025-001

Thanks, and sorry for the nudge if it's already sorted!

Finance Team | Travel Corporation India
accounts@travelcorporationindia.com | +91-124-4352500
```

**Stage 4 — 28 days overdue**
```
Subject: FINAL NOTICE – Invoice #INV-2025-005 – Immediate Action Required

Dear Mr. Weber,

This is our final reminder. Invoice #INV-2025-005 for Rs.95,000 is now
28 days overdue. Three previous reminders have gone unanswered.

Payment must be received within 24 hours or this will be escalated to
our legal and recovery team.

Pay now: https://pay.tci.com/INV-2025-005
Call us: +91-124-4352500

Finance Team | Travel Corporation India
```

---

## What I learned

Dry-run first was the best call I made. Ran this 30+ times during dev without once worrying about hitting a real inbox.

Pydantic validation caught more issues than expected — Gemini does occasionally return slightly off JSON when the prompt is ambiguous. Tightening the prompt alongside schema enforcement fixed it.

Labelling every prompt field explicitly (`Client Name: Rajesh Kapoor` instead of just interpolating the value) was the most effective single thing I did against hallucination. Simple but it works.

---

Built for TCI AI Enablement Internship 2026
