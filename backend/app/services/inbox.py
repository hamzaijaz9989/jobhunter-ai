"""Classify recruiter e-mails and link them to applications. Rule-based, explainable, local."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Application, Company, EmailMessage
from app.services.discovery import norm_company
from app.services.vacancy_risk import registrable_domain

RULES: list[tuple[str, re.Pattern]] = [(k, re.compile(p, re.I)) for k, p in [
    ("rejection", r"unfortunately|regret to inform|not (to )?(move|proceed) forward|decided to (pursue|move forward with) other|"
                  r"other candidates|leider (m.ssen|k.nnen|haben)|absage|nicht (weiter )?ber.cksichtigen|anderen? (bewerber|kandidat)|"
                  r"f.r einen anderen|nicht in die engere wahl"),
    ("interview", r"\binterview\b|vorstellungsgespr.ch|kennenlerngespr.ch|einladung zu(m| einem)|invite you (to|for)|"
                  r"schedule (a|an) (call|meeting|chat)|telefoninterview|video ?call|termin(vorschlag|vereinbarung)|calendly"),
    ("documents_request", r"(send|provide|upload) (us )?(your |the )?(additional |further )?(documents|certificates|references|"
                          r"transcripts)|(unterlagen|zeugnisse|nachweise) (nach)?(reichen|senden|zukommen)|fehlende unterlagen"),
    ("acknowledgement", r"(received|receipt of) your application|thank you for (your )?(applying|application)|"
                        r"(eingang|erhalt) (ihrer|deiner) bewerbung|vielen dank f.r (ihre|deine) bewerbung|"
                        r"bewerbung (ist )?(bei uns )?eingegangen|application (has been )?(received|submitted)"),
]]
ORDER = ["interview", "rejection", "documents_request", "acknowledgement"]
STATUS_RANK = {"submission_unclear": 0, "submitted": 1, "response_received": 2, "interview_scheduled": 3,
               "interview_completed": 4, "offer": 5, "rejected": 5}


def classify(subject: str, body: str, sender: str, alert_senders: list[str]) -> str:
    dom = sender.split("@")[-1].lower()
    text = f"{subject}\n{body[:6000]}"
    if any(dom == s or dom.endswith("." + s) for s in alert_senders) and re.search(r"job|stelle|vacanc|position", text, re.I):
        hits = {k for k, p in RULES if p.search(text)}
        if not hits & {"interview", "rejection"}:
            return "job_alert"
    hits = {k for k, p in RULES if p.search(text)}
    if "rejection" in hits and "interview" in hits:
        # "unfortunately the interview slot..." vs "we invite you to an interview" - prefer the subject line
        sh = {k for k, p in RULES if p.search(subject)}
        return "interview" if "interview" in sh and "rejection" not in sh else "rejection"
    for k in ORDER:
        if k in hits:
            return k
    return "recruiter" if re.search(r"bewerbung|application|position|stelle|recruit", text, re.I) else "other"


def link(db: Session, sender: str, subject: str, body: str, thread_id: str | None) -> tuple[int | None, int | None]:
    """-> (application_id, company_id). Thread of an e-mail we sent > sender domain > company name in subject."""
    if thread_id:
        m = db.scalar(select(EmailMessage).where(EmailMessage.thread_id == thread_id, EmailMessage.application_id.isnot(None)))
        if m:
            return m.application_id, m.company_id
    dom = registrable_domain(sender.split("@")[-1].lower())
    apps = list(db.execute(select(Application, Company).join(Company, Company.id == Application.company_id, isouter=True)
                           .order_by(Application.id.desc())))
    for a, c in apps:
        if c and c.domain and registrable_domain(c.domain) == dom:
            return a.id, c.id
    if a_rec := next(((a, c) for a, c in apps if a.recipient and a.recipient.lower() == sender.lower()), None):
        return a_rec[0].id, a_rec[1].id if a_rec[1] else None
    subj = norm_company(subject)
    for a, c in apps:
        n = norm_company(c.name) if c else ""
        if n and len(n) >= 4 and re.search(r"(^| )" + re.escape(n) + r"( |$)", subj):
            return a.id, c.id
    return None, None


def apply_effect(db: Session, app: Application, cls: str, msg: EmailMessage) -> dict[str, Any] | None:
    """Move the application forward based on the reply. Never moves it backwards."""
    from app.services.applications import event, mark

    target = {"interview": "response_received", "documents_request": "response_received",
              "rejection": "rejected"}.get(cls)
    if cls == "acknowledgement":
        if app.status in ("submission_unclear", "submitting"):
            app.submitted_at = app.submitted_at or msg.sent_at
            app.submission_evidence = {"type": "confirmation_email", "email_id": msg.id, "from": msg.from_addr,
                                       "subject": msg.subject}
            mark(db, app, "submitted", f"confirmation e-mail from {msg.from_addr}", "agent")
            return {"status": "submitted"}
        event(db, app, "email", f"Confirmation e-mail: {msg.subject}", "agent", {"email_id": msg.id})
        return None
    event(db, app, "email", f"{cls.replace('_', ' ').title()}: {msg.subject}", "agent", {"email_id": msg.id})
    if target and STATUS_RANK.get(target, 0) > STATUS_RANK.get(app.status, -1) and app.status in STATUS_RANK:
        mark(db, app, target, f"{cls.replace('_', ' ')} e-mail from {msg.from_addr}", "agent", {"email_id": msg.id})
        return {"status": target}
    return None
