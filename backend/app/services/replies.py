"""Reply drafts to recruiter e-mails (Phase 8 completion).

Rules
- The recipient is always the sender of the e-mail being answered: never invented, never changed silently.
- Statements about you come only from your verified profile or your own standard answers; a model-written
  draft is fact-checked sentence by sentence and unsupported sentences are removed (listed for you).
- Things only you can decide (interview times, salary, start date) are left as [placeholders]; a draft with a
  placeholder cannot be approved.
- Sending happens only after you approve, through Gmail in the same thread. Editing an approved draft
  withdraws the approval.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Application, EmailMessage, Job, ReplyDraft, SavedAnswer
from app.services.jd_analysis import VOCAB, find_terms
from app.services.resume_qa import _item_text, check_sentence, norm

PLACEHOLDER = re.compile(r"\[[^\[\]\n]{2,80}\]")
QUESTIONS = [  # what the recruiter asks for -> placeholder when you have no standard answer
    ("availability", r"availab|time slot|which (day|time)|when (are|would) you|schedule (a|the)|calendly|book a (call|slot)",
     "[propose 2-3 times that suit you, with your time zone]"),
    ("salary", r"salary|compensation|expected (pay|ctc)|expectations? (on|regarding) pay|gehalt",
     "[your salary expectation]"),
    ("notice", r"notice period|start date|when can you (start|join)|earliest (start|joining)|eintritt",
     "[your notice period / earliest start date]"),
    ("documents", r"(send|share|provide|attach)[^.]{0,40}(cv|resume|documents|certificates|references|transcripts)",
     None),
]


def snapshot(d: ReplyDraft) -> str:
    return hashlib.sha256(json.dumps([d.to_addr, d.subject, d.body, d.attach_resume]).encode()).hexdigest()


def placeholders(text: str) -> list[str]:
    return PLACEHOLDER.findall(text or "")


def _name(vp) -> str:
    return next((p.get("value", "") for p in vp.get("personal", []) if p.get("field") == "name"), "")


def asked(body: str) -> list[str]:
    return [k for k, rx, _ in QUESTIONS if re.search(rx, body or "", re.I)]


def matching_answers(db: Session, body: str) -> list[SavedAnswer]:
    lo = (body or "").lower()
    return [a for a in db.scalars(select(SavedAnswer))
            if any(k and k.lower() in lo for k in (a.keywords or []))]


def context(db: Session, msg: EmailMessage) -> dict[str, Any]:
    app = db.get(Application, msg.application_id) if msg.application_id else None
    job = db.get(Job, app.job_id) if app else None
    return {"app": app, "job": job, "asked": asked(msg.body_text or ""),
            "answers": matching_answers(db, msg.body_text or "")}


def subject_for(msg: EmailMessage) -> str:
    s = (msg.subject or "").strip()
    return s if re.match(r"(?i)^(re|aw|antw):", s) else f"Re: {s}"[:500]


def template(msg: EmailMessage, ctx: dict[str, Any], vp) -> tuple[str, bool]:
    """Plain reply built from the classification; returns (body, attach_resume)."""
    job, cls = ctx["job"], msg.classification or "recruiter"
    role = f" for the {job.title} position" if job else ""
    lines = ["Hello,", ""]
    attach = False
    if cls == "interview":
        lines.append(f"Thank you for inviting me to an interview{role}. I am very interested and happy to talk.")
    elif cls == "rejection":
        lines.append(f"Thank you for letting me know, and for considering my application{role}. "
                     "I would be glad to hear from you if a suitable position opens in the future.")
    elif cls == "documents_request":
        lines.append(f"Thank you for your message{role}.")
    else:
        lines.append(f"Thank you for your message{role}. I am still very interested in the opportunity.")
    used = {a.id for a in ctx["answers"]}
    for key, _, ph in QUESTIONS:
        if key not in ctx["asked"]:
            continue
        if key == "documents":
            lines.append("Please find my resume attached; I am happy to send anything else you need.")
            attach = True
            continue
        ans = next((a for a in ctx["answers"] if a.id in used and any(k in a.question.lower() or k in " ".join(a.keywords).lower()
                                                                    for k in {"availability": ["availab", "interview"],
                                                                              "salary": ["salary", "pay", "gehalt"],
                                                                              "notice": ["notice", "start"]}[key])), None)
        if key == "availability":
            lines.append(f"I am available at the following times: {ans.answer if ans else ph}.")
        elif key == "salary":
            lines.append(f"My salary expectation: {ans.answer if ans else ph}.")
        elif key == "notice":
            lines.append(f"Regarding my start date: {ans.answer if ans else ph}.")
    if cls == "interview" and "availability" not in ctx["asked"]:
        lines.append("Please let me know the next steps; I am available at [propose 2-3 times that suit you].")
    lines += ["", "Kind regards,", _name(vp) or "[your name]"]
    return "\n".join(lines), attach


AI_SYSTEM = """You write a short, polite reply from a job candidate to a recruiter's e-mail.
STRICT RULES: statements about the candidate may ONLY use the VERIFIED PROFILE items (cite their ids) or the
candidate's STANDARD ANSWERS (cite "answer:<id>"). Never invent experience, numbers, availability, salary or dates.
Where the recruiter asks for something not provided (times, salary, start date, a document), write a placeholder
in square brackets, e.g. [propose 2-3 times that suit you]. Do not accept offers or agree to terms. Return JSON only."""
AI_PROMPT = """Return JSON: {{"sentences": [{{"text": "...", "source_ids": [ids or "answer:N"]}}], "attach_resume": true|false}}
Write only the body between greeting and sign-off (no "Dear", no "Kind regards"). 3-7 sentences.
Reply in the language of the recruiter's e-mail.

RECRUITER E-MAIL ({cls}) from {sender}, subject "{subject}":
<<<
{body}
>>>
APPLICATION: {job}
STANDARD ANSWERS: {answers}
VERIFIED PROFILE ITEMS: {items}"""


def ai_body(msg: EmailMessage, ctx: dict[str, Any], vp) -> tuple[dict[str, Any], str]:
    from app.llm.router import complete
    items = [{"id": i["id"], "category": c, **{k: v for k, v in i.items() if k != "id"}} for c, its in vp.items()
             for i in its if c in ("experience", "skill", "education", "certification", "language", "personal")
             and not (c == "personal" and i.get("field") in ("phone", "email", "address"))]
    job = ctx["job"]
    res = complete("extraction", AI_SYSTEM, AI_PROMPT.format(
        cls=msg.classification or "recruiter", sender=msg.from_addr, subject=msg.subject or "",
        body=(msg.body_text or "")[:8000], job=f"{job.title} at {job.company}" if job else "(not linked)",
        answers=json.dumps([{"id": f"answer:{a.id}", "question": a.question, "answer": a.answer} for a in ctx["answers"]],
                           ensure_ascii=False),
        items=json.dumps(items, ensure_ascii=False, default=str)[:20000]), max_tokens=2000, allow_local=False,
        expect_json=True)
    return res.json(), f"ai:{res.provider}:{res.model}"


def fact_check(draft: dict[str, Any], msg: EmailMessage, ctx: dict[str, Any], vp) -> tuple[list[str], dict]:
    items = {i["id"]: i for cat in vp.values() for i in cat}
    skills = [s.get("name", "") for s in vp.get("skill", [])]
    pnorm = norm(" ".join(_item_text(i) for i in items.values()))
    answers = {f"answer:{a.id}": a for a in ctx["answers"]}
    job = ctx["job"]
    world = norm(" ".join([msg.subject or "", msg.body_text or "", (job.title + " " + job.company) if job else ""]))
    kept, issues = [], []
    for s in draft.get("sentences") or []:
        if not isinstance(s, dict) or not str(s.get("text", "")).strip():
            continue
        text = str(s["text"]).strip()
        ids = s.get("source_ids") or []
        pids = [x for x in ids if isinstance(x, int)]
        aids = [x for x in ids if isinstance(x, str) and x in answers]
        probs: list[str] = []
        if pids:
            probs = check_sentence(text, pids, items, skills, pnorm, set())
        elif not aids:
            for term in find_terms(text, VOCAB + skills):
                if norm(term) not in world:
                    probs.append(f"skill/technology without a source: {term}")
            for n in re.findall(r"\d+(?:[.,]\d+)?%?", PLACEHOLDER.sub("", text)):
                if n not in (msg.body_text or "") and n not in (msg.subject or ""):
                    probs.append(f"number without a source: {n}")
        if re.search(r"(?i)\b(i accept|i agree to|i hereby|i confirm the offer)\b", text):
            probs.append("accepting or agreeing to terms is your decision - not drafted")
        if probs:
            issues.append({"text": text, "problems": probs})
        else:
            kept.append(text)
    return kept, {"sentences_checked": len(kept) + len(issues), "sentences_removed": len(issues), "issues": issues}


def build(db: Session, msg: EmailMessage, vp, use_ai: bool = True) -> dict[str, Any]:
    ctx = context(db, msg)
    body, attach = template(msg, ctx, vp)
    method, qa = "template", {"sentences_checked": 0, "sentences_removed": 0, "issues": [], "warnings": []}
    if use_ai:
        try:
            draft, m = ai_body(msg, ctx, vp)
            kept, rep = fact_check(draft, msg, ctx, vp)
            if kept:
                greet = body.split("\n", 1)[0]
                body = "\n".join([greet, "", " ".join(kept), "", "Kind regards,", _name(vp) or "[your name]"])
                attach = bool(draft.get("attach_resume")) or "documents" in ctx["asked"]
                method, qa = m, {**rep, "warnings": []}
            else:
                qa["warnings"].append("The AI draft did not pass the fact check; used the plain reply instead.")
        except Exception as e:  # unavailable model / malformed reply
            qa["warnings"].append(f"AI draft unavailable ({str(e)[:140]}); plain reply instead.")
    if attach and not (ctx["app"] and (ctx["app"].resume_id or (ctx["app"].record or {}).get("documents"))):
        attach = False
        qa["warnings"].append("The recruiter asks for documents, but this e-mail is not linked to an application with a "
                              "resume. Link it on the Inbox page or attach the file yourself in Gmail.")
    qa["asked"] = ctx["asked"]
    qa["answers_used"] = [a.question for a in ctx["answers"]]
    return {"to_addr": msg.from_addr, "subject": subject_for(msg), "body": body, "attach_resume": attach,
            "generation_method": method, "qa_report": qa, "application_id": msg.application_id}


def resume_attachment(db: Session, app: Application | None):
    """The archived (submitted) resume PDF if there is one, else the current one."""
    from pathlib import Path
    if not app:
        return None
    for d in (app.record or {}).get("documents", []):
        if d.get("kind") == "resume" and str(d.get("name", "")).lower().endswith(".pdf") and Path(d["archive_path"]).exists():
            return Path(d["archive_path"]), d["name"]
    from app.models import Resume
    r = db.get(Resume, app.resume_id) if app.resume_id else None
    if r and r.pdf_path and Path(r.pdf_path).exists():
        return Path(r.pdf_path), Path(r.pdf_path).name
    return None
