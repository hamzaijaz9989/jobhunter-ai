"""Cover letters grounded in verified profile facts.

Two paths, both QA-checked sentence by sentence:
* deterministic: fixed framing sentences (job title / company only) + verified facts quoted as stored;
* AI (optional): the model must cite profile item ids for every factual sentence. A sentence that cites
  nothing may only frame (no numbers, skills, names or claims); failing sentences are dropped.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.services.profile import norm
from app.services.resume_builder import fmt_date
from app.services.resume_qa import VOCAB, _cap_words, _in, _item_text, _numbers, check_sentence, find_terms

T = {
    "en": {"hello": "Dear Hiring Team,", "open": "I am applying for the position of {title} at {company}.",
           "role": "As {title} at {employer} ({start} – {end}), my work included: {items}.",
           "skills": "Skills from my profile that match this role: {skills}.",
           "edu": "I hold a {degree} from {institution}.",
           "close": "I would welcome the opportunity to discuss how I can contribute to {company}.",
           "regards": "Kind regards,", "today": "present", "subject": "Application: {title}"},
    "de": {"hello": "Sehr geehrte Damen und Herren,", "open": "hiermit bewerbe ich mich auf die Position {title} bei {company}.",
           "role": "Als {title} bei {employer} ({start} – {end}) gehörten zu meinen Aufgaben: {items}.",
           "skills": "Kenntnisse aus meinem Profil, die zu dieser Stelle passen: {skills}.",
           "edu": "Ich habe einen Abschluss {degree} der {institution}.",
           "close": "Über die Gelegenheit, mich persönlich vorzustellen, freue ich mich sehr.",
           "regards": "Mit freundlichen Grüßen", "today": "heute", "subject": "Bewerbung: {title}"},
}

SYSTEM = ("You write concise, professional cover letters. You may ONLY use facts from the candidate items "
          "provided. Never invent employers, titles, numbers, skills, degrees, certifications or achievements. "
          "Every sentence that states a fact about the candidate must cite the ids of the items it uses. "
          "Return JSON only.")
PROMPT = """Write a cover letter in {lang} for the position "{title}" at "{company}".
Vacancy requirements: {req}
Vacancy responsibilities: {resp}

Candidate items (the only facts you may use; cite their "id"):
{items}

Rules: 3-4 short paragraphs, 180-280 words, no greeting line and no sign-off (added separately).
Each paragraph is a list of sentences. Sentences without facts about the candidate (e.g. interest in the role)
must have "source_ids": [] and must not contain numbers, skills, tools or names other than the job title and company.
Return: {{"paragraphs": [[{{"text": "...", "source_ids": [12]}}]]}}"""


def _name(vp: dict) -> str:
    return next((p.get("value", "") for p in vp.get("personal", []) if p.get("field") == "name"), "")


def framing_problems(text: str, job: dict, verified_skills: list[str], profile_norm: str) -> list[str]:
    """A sentence without sources may only talk about the job/company, never about the candidate's facts."""
    jn = norm(f"{job.get('title', '')} {job.get('company', '')}")
    probs = []
    nums = _numbers(text) - _numbers(f"{job.get('title', '')} {job.get('company', '')}")
    if nums:
        probs.append(f"numbers without a source: {sorted(nums)}")
    for term in find_terms(text, VOCAB + verified_skills):
        if not _in(term, jn):
            probs.append(f"skill/technology without a source: {term}")
    for w in _cap_words(text):
        if not (_in(w, jn) or _in(w, profile_norm)) and w not in VOCAB:
            probs.append(f"name/term not in vacancy or profile: {w}")
    return probs


def deterministic(vp: dict, job: dict, analysis: dict | None, lang: str) -> dict[str, Any]:
    t = T[lang]
    paras: list[list[dict]] = [[{"text": t["open"].format(title=job["title"], company=job["company"]), "source_ids": []}]]
    exps = sorted(vp.get("experience", []), key=lambda e: str(e.get("start") or ""), reverse=True)
    for e in exps[:2]:
        items = [x for x in (e.get("achievements") or [])[:1] + (e.get("responsibilities") or [])[:2] if x]
        if not items or not e.get("title") or not e.get("employer"):
            continue
        paras.append([{"text": t["role"].format(title=e["title"], employer=e["employer"],
                                                 start=fmt_date(e.get("start"), lang) or "?",
                                                 end=fmt_date(e.get("end"), lang) if e.get("end") else t["today"],
                                                 items="; ".join(i.rstrip(".") for i in items)),
                       "source_ids": [e["id"]]}])
    req = {norm(s) for s in (analysis or {}).get("required_skills", []) + (analysis or {}).get("nice_to_have", [])}
    skills = [s for s in vp.get("skill", []) if s.get("name") and (not req or norm(s["name"]) in req)]
    if skills:
        paras.append([{"text": t["skills"].format(skills=", ".join(s["name"] for s in skills[:10])),
                       "source_ids": [s["id"] for s in skills[:10]]}])
    edu = next(iter(vp.get("education", [])), None)
    if edu and edu.get("degree") and edu.get("institution"):
        paras.append([{"text": t["edu"].format(degree=edu["degree"], institution=edu["institution"]),
                       "source_ids": [edu["id"]]}])
    paras.append([{"text": t["close"].format(company=job["company"]), "source_ids": []}])
    return {"paragraphs": paras}


def ai_draft(vp: dict, job: dict, analysis: dict | None, lang: str) -> tuple[dict[str, Any], str]:
    from app.llm.router import complete

    items = [{"id": i["id"], "category": c, **{k: v for k, v in i.items() if k != "id"}}
             for c in ("experience", "project", "achievement", "skill", "education", "certification", "language")
             for i in vp.get(c, [])]
    res = complete("reasoning", SYSTEM, PROMPT.format(
        lang="German" if lang == "de" else "English", title=job["title"], company=job["company"],
        req=", ".join((analysis or {}).get("required_skills", [])[:25]),
        resp="; ".join((analysis or {}).get("responsibilities", [])[:6]),
        items=json.dumps(items, ensure_ascii=False, default=str)[:30000]), max_tokens=2500, allow_local=False, expect_json=True)
    data = res.json()
    paras = []
    for p in data.get("paragraphs", []) if isinstance(data, dict) else []:
        sents = [{"text": str(s.get("text", "")).strip(), "tailored": True,
                  "source_ids": [int(i) for i in s.get("source_ids", []) if str(i).isdigit()]}
                 for s in (p if isinstance(p, list) else []) if isinstance(s, dict) and str(s.get("text", "")).strip()]
        if sents:
            paras.append(sents)
    if not paras:
        raise ValueError("model returned no usable paragraphs")
    return {"paragraphs": paras}, f"{res.provider}:{res.model}"


def qa(content: dict, vp: dict, job: dict) -> tuple[dict, dict]:
    """Drop every sentence that is not supported. Returns (clean content, report)."""
    items = {i["id"]: i for cat in vp.values() for i in cat}
    skills = [s.get("name", "") for s in vp.get("skill", [])]
    pnorm = norm(" ".join(_item_text(i) for i in items.values()))
    issues, kept_paras, checked = [], [], 0
    for p in content["paragraphs"]:
        kept = []
        for s in p:
            checked += 1
            probs = (check_sentence(s["text"], s["source_ids"], items, skills, pnorm, set()) if s["source_ids"]
                     else framing_problems(s["text"], job, skills, pnorm))
            if probs:
                issues.append({"text": s["text"], "problems": probs})
            else:
                kept.append(s)
        if kept:
            kept_paras.append(kept)
    return {"paragraphs": kept_paras}, {"sentences_checked": checked, "sentences_removed": len(issues),
                                        "issues": issues, "passed": True}


def finalize(content: dict, vp: dict, job: dict, lang: str) -> dict[str, Any]:
    t = T[lang]
    contact = [p.get("value") for p in vp.get("personal", []) if p.get("field") in ("email", "phone", "location")]
    return {**content, "salutation": t["hello"], "closing": t["regards"], "name": _name(vp),
            "contact": [c for c in contact if c], "subject": t["subject"].format(title=job["title"]), "language": lang}


def plain_text(c: dict) -> str:
    body = "\n\n".join(" ".join(s["text"] for s in p) for p in c["paragraphs"])
    return f"{c['salutation']}\n\n{body}\n\n{c['closing']}\n{c['name']}"


def render(c: dict, docx_path: Path, pdf_path: Path) -> None:
    import docx
    from docx.shared import Pt

    d = docx.Document()
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(11)
    head = d.add_paragraph()
    r = head.add_run(c["name"])
    r.bold, r.font.size = True, Pt(14)
    if c.get("contact"):
        d.add_paragraph(" · ".join(c["contact"]))
    d.add_paragraph(c.get("subject", "")).runs[0].bold = True
    for block in plain_text(c).split("\n\n"):
        d.add_paragraph(block)
    d.save(str(docx_path))

    from xml.sax.saxutils import escape

    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    from app.services.render import TEMPLATES, _pdf_fonts

    reg, bold, _ = _pdf_fonts(TEMPLATES["modern"])
    body = ParagraphStyle("b", fontName=reg, fontSize=11, leading=15, spaceAfter=9)
    story = [Paragraph(escape(c["name"]), ParagraphStyle("n", fontName=bold, fontSize=15, leading=19))]
    if c.get("contact"):
        story.append(Paragraph(escape(" · ".join(c["contact"])), body))
    story += [Spacer(1, 10), Paragraph(escape(c.get("subject", "")), ParagraphStyle("s", parent=body, fontName=bold))]
    for block in plain_text(c).split("\n\n"):
        story.append(Paragraph(escape(block).replace("\n", "<br/>"), body))
    SimpleDocTemplate(str(pdf_path), pagesize=A4, leftMargin=inch, rightMargin=inch, topMargin=inch,
                      bottomMargin=inch, title=c.get("subject", "Cover letter"), author=c["name"]).build(story)


def safe_filename(s: str, n: int = 40) -> str:
    return (re.sub(r"[^A-Za-z0-9]+", "-", s or "").strip("-")[:n]) or "x"
