"""Interview preparation & mock interview (Phase 9).

Active only for applications that received a relevant response (a reply, an interview invitation,
an interview or an offer) - never for applications still waiting.

Sources, in this order: the frozen application record (exact job description and resume that were sent),
the company research, the requirement analysis, and your VERIFIED profile. Suggested answers are built
from verified facts only and fact-checked sentence by sentence like cover letters; anything unsupported
is removed. Without a model, JobHunter still prepares questions with talking points (your verified facts)
instead of written answers.
"""
from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Application, Company, InterviewPrep, Job, Resume
from app.services.jd_analysis import analyze, find_terms
from app.services.resume_qa import VOCAB, _item_text, check_sentence, norm

LANGUAGES = {"english", "urdu", "arabic", "german", "french", "spanish", "mandarin", "chinese", "japanese",
             "turkish", "hindi", "punjabi", "italian", "dutch", "portuguese", "russian", "korean"}
ELIGIBLE = {"response_received", "interview_scheduled", "interview_completed", "offer"}


def eligible(db: Session, app: Application) -> tuple[bool, str]:
    from app.services.analytics import reached
    st = reached(db, app)
    if st & ELIGIBLE:
        return True, "received a response" if not st & {"interview_scheduled", "interview_completed"} else "interview"
    return False, ("Interview preparation starts when this application receives a response or an interview "
                   "invitation (it stays inactive until then).")


def activate(db: Session, app: Application, trigger: str) -> int | None:
    """Queue preparation automatically the first time an application becomes eligible."""
    from app.core.engine import engine
    ok, _ = eligible(db, app)
    if not ok or db.scalar(select(InterviewPrep.id).where(InterviewPrep.application_id == app.id)):
        return None
    tid, _ = engine.enqueue("interview_prep", {"application_id": app.id, "trigger": trigger}, priority=50,
                            max_attempts=2, idempotency_key=f"interview_prep:{app.id}:auto", db=db)
    return tid


# ---------------------------------------------------------------- gathering
def gather(db: Session, app: Application, vp: dict[str, list[dict]]) -> dict[str, Any]:
    job = db.get(Job, app.job_id)
    rec = app.record or {}
    jd = (rec.get("job") or {}).get("description") or job.description or ""
    comp = db.get(Company, app.company_id or job.company_id) if (app.company_id or job.company_id) else None
    r = db.get(Resume, app.resume_id) if app.resume_id else None
    analysis = job.analysis or analyze(job.title, jd, [s.get("name", "") for s in vp.get("skill", [])])
    docs = [d for d in rec.get("documents", []) if d["kind"] == "resume"]
    return {
        "job": {"title": job.title, "company": job.company, "location": job.location, "description": jd,
                "source": "frozen application record" if rec else "current vacancy (not submitted yet)"},
        "company": comp and {"name": comp.name, "website": comp.website, "summary": comp.summary,
                             "trust_level": comp.trust_override or comp.trust_level,
                             "research_status": comp.research_status,
                             "evidence": [{"check": e.get("check"), "detail": e.get("detail"), "url": e.get("url")}
                                          for e in (comp.evidence or [])[:8]]},
        "resume": {"archived_files": [d["name"] for d in docs], "version": r.version if r else None,
                   "template": r.template if r else None,
                   "experience": [{"title": e.get("title"), "employer": e.get("employer"), "start": e.get("start"),
                                   "end": e.get("end")} for e in ((r.content or {}).get("experience", []) if r else [])]},
        "analysis": {k: analysis.get(k) for k in ("seniority", "years_required", "required_skills",
                                                   "preferred_skills", "responsibilities", "qualifications")},
    }


def _talking_points(term: str, vp: dict[str, list[dict]], limit: int = 3) -> list[dict[str, Any]]:
    """Verified facts that mention a requirement (experience lines first)."""
    out = []
    t = norm(term)
    for e in vp.get("experience", []):
        for line in [*(e.get("responsibilities") or []), *(e.get("achievements") or [])]:
            if t and t in norm(line):
                out.append({"text": f"{line} ({e.get('title')}, {e.get('employer')})", "source_id": e["id"]})
    for p in vp.get("project", []):
        if t and t in norm(_item_text(p)):
            out.append({"text": f"Project {p.get('name')}: {p.get('description') or ''}".strip(" :")[:200], "source_id": p["id"]})
    for cat, label in (("certification", "Certification"), ("skill", "Verified skill"), ("language", "Language")):
        for i in vp.get(cat, []):
            name = i.get("name") or ""
            if t and t in norm(name):
                extra = f" ({i.get('proficiency') or i.get('issuer') or ''})" if (i.get("proficiency") or i.get("issuer")) else ""
                out.append({"text": f"{label}: {name}{extra}", "source_id": i["id"]})
    seen, uniq = set(), []
    for p in out:
        if p["text"] not in seen:
            seen.add(p["text"])
            uniq.append(p)
    return uniq[:limit]


def _years(vp: dict[str, list[dict]]) -> float:
    import datetime as dt
    total = 0.0
    for e in vp.get("experience", []):
        try:
            s = dt.date.fromisoformat((e.get("start") or "")[:7] + "-01")
            end = e.get("end")
            f = dt.date.today() if not end or str(end).lower() in ("present", "now", "current") else \
                dt.date.fromisoformat(str(end)[:7] + "-01")
            total += max(0, (f - s).days) / 365.25
        except ValueError:
            continue
    return round(total, 1)


def deterministic(ctx: dict[str, Any], vp: dict[str, list[dict]]) -> dict[str, Any]:
    a, job, comp = ctx["analysis"], ctx["job"], ctx["company"] or {}
    exps = vp.get("experience", [])
    qs: list[dict[str, Any]] = []

    def q(cat: str, text: str, why: str, points: list[dict] | None = None, note: str | None = None):
        qs.append({"id": f"q{len(qs) + 1}", "category": cat, "question": text, "why": why,
                   "answer": [], "talking_points": points or [], "note": note})

    q("motivation", "Tell me about yourself.", "Opening question in almost every interview.",
      [{"text": f"{e.get('title')} at {e.get('employer')} ({e.get('start')} – {e.get('end') or 'present'})",
        "source_id": e["id"]} for e in exps[:3]])
    q("motivation", f"Why do you want to join {job['company']} as {job['title']}?",
      "Tests your research and motivation.",
      note=("Use what you know about the company: " + comp["summary"][:300]) if comp.get("summary")
      else "Read the company's website before the interview - JobHunter has no research summary yet.")
    langs = [s for s in (a.get("required_skills") or []) if s.lower() in LANGUAGES]
    for lang in langs:
        pts = _talking_points(lang, vp)
        q("role" if pts else "gap", f"The role requires {lang}. How would you rate your {lang}?",
          f"'{lang}' is a stated language requirement.", pts,
          None if pts else f"{lang} is not in your verified profile. Say honestly what your level is.")
    for skill in [s for s in (a.get("required_skills") or []) if s not in langs][:6]:
        pts = _talking_points(skill, vp)
        q("role", f"How have you used {skill} in your work so far?", f"'{skill}' is a stated requirement.", pts,
          None if pts else f"'{skill}' is not in your verified profile. Be honest: say what is close to it and how "
                           "you would get up to speed - do not claim experience you do not have.")
    for resp in (a.get("responsibilities") or [])[:3]:
        terms = find_terms(resp, VOCAB + [s.get("name", "") for s in vp.get("skill", [])])
        pts = [p for t in terms[:3] for p in _talking_points(t, vp, 1)]
        q("role", f"This role includes: \"{resp[:160]}\". How would you approach that?",
          "Taken from the job description's responsibilities.", pts)
    tech = [s for s in (a.get("required_skills") or []) + (a.get("preferred_skills") or [])
            if s in VOCAB and s.lower() not in LANGUAGES][:4]
    for t in tech:
        q("technical", f"Walk me through how you would use {t} day to day in this role.",
          f"Practical check of '{t}'.", _talking_points(t, vp))
    q("behavioral", "Tell me about a time you missed a target or lost a deal. What did you learn?",
      "Common behavioural question - answer with Situation, Task, Action, Result.",
      [{"text": f"{e.get('title')} at {e.get('employer')}", "source_id": e["id"]} for e in exps[:2]])
    q("behavioral", "Describe a situation where you had to handle a difficult client or objection.",
      "Common behavioural question - answer with Situation, Task, Action, Result.")
    yr, have = a.get("years_required"), _years(vp)
    if yr and have < yr:
        q("gap", f"The role asks for {yr}+ years of experience; you have about {have}. Why should we consider you?",
          "Your verified experience is below the stated requirement.",
          note="Acknowledge it plainly, then point to the most relevant verified work and how fast you ramp up.")
    asks = [{"question": f"How is success measured for the {job['title']} in the first 90 days?",
             "why": "Shows you think about results."},
            {"question": "What does the team look like, and who would I work with most closely?",
             "why": "Helps you judge the role."},
            {"question": "What are the biggest challenges the team is facing right now?", "why": "Shows interest."},
            {"question": "What are the next steps in the process?", "why": "Practical."}]
    loc = job.get("location") or ""
    if re.search(r"remote|apac|emea|countries", loc, re.I):
        asks.insert(1, {"question": "Which regions or time zones would I cover, and what are the working hours?",
                        "why": f"The vacancy location is '{loc[:80]}'."})
    return {"questions": qs, "questions_to_ask": asks}


AI_SYSTEM = """You prepare a candidate for a job interview.
STRICT RULES: answers may ONLY use facts from the VERIFIED PROFILE items (cite their ids in source_ids for every
sentence that states a fact about the candidate). Never invent employers, numbers, results, tools or skills.
Sentences without source_ids may only talk about the job or company, using facts from the job description or
company summary. Return ONLY JSON."""
AI_PROMPT = """Return JSON:
{{"questions": [{{"category": "motivation|role|technical|behavioral|gap", "question": "...",
  "why": "which requirement it tests", "answer": [{{"text": "one sentence", "source_ids": [ids]}}]}}],
 "questions_to_ask": [{{"question": "...", "why": "..."}}]}}
Make 10-14 likely questions (incl. 2-4 technical/practical ones for the stated tools/skills, behavioural ones,
and gaps where the profile does not meet a requirement - for gaps, answer honestly) and 5 questions the
candidate can ask the company, based on the job description and company summary.

JOB: {title} at {company}
JOB DESCRIPTION:
<<<
{jd}
>>>
REQUIREMENTS: {analysis}
COMPANY SUMMARY: {company_summary}
VERIFIED PROFILE ITEMS:
{items}"""


def ai_questions(ctx: dict[str, Any], vp: dict[str, list[dict]]) -> tuple[dict[str, Any], str]:
    from app.llm.router import complete
    items = [{"id": i["id"], "category": c, **{k: v for k, v in i.items() if k != "id"}} for c, its in vp.items() for i in its]
    res = complete("reasoning", AI_SYSTEM, AI_PROMPT.format(
        title=ctx["job"]["title"], company=ctx["job"]["company"], jd=ctx["job"]["description"][:12000],
        analysis=json.dumps(ctx["analysis"], ensure_ascii=False)[:3000],
        company_summary=((ctx["company"] or {}).get("summary") or "(none)")[:1500],
        items=json.dumps(items, ensure_ascii=False, default=str)[:30000]),
        max_tokens=6000, allow_local=False, expect_json=True)
    return res.json(), f"ai:{res.provider}:{res.model}"


def fact_check(draft: dict[str, Any], ctx: dict[str, Any], vp: dict[str, list[dict]]) -> tuple[dict, dict]:
    """Drop every answer sentence that is not supported; drop questions-to-ask that name unknown things."""
    items = {i["id"]: i for cat in vp.values() for i in cat}
    skills = [s.get("name", "") for s in vp.get("skill", [])]
    pnorm = norm(" ".join(_item_text(i) for i in items.values()))
    world = norm(" ".join([ctx["job"]["title"], ctx["job"]["company"], ctx["job"]["description"],
                           (ctx["company"] or {}).get("summary") or ""]))
    issues, checked = [], 0

    def framing(text: str) -> list[str]:
        probs = []
        for term in find_terms(text, VOCAB + skills):
            if norm(term) not in world:
                probs.append(f"skill/technology without a source: {term}")
        for n in re.findall(r"\d+(?:[.,]\d+)?%?", text):
            if n not in ctx["job"]["description"]:
                probs.append(f"number without a source: {n}")
        return probs

    qs = []
    for i, qd in enumerate(draft.get("questions") or []):
        if not isinstance(qd, dict) or not str(qd.get("question", "")).strip():
            continue
        kept = []
        for s in qd.get("answer") or []:
            if not isinstance(s, dict) or not str(s.get("text", "")).strip():
                continue
            checked += 1
            ids = [x for x in (s.get("source_ids") or []) if isinstance(x, int)]
            probs = check_sentence(s["text"], ids, items, skills, pnorm, set()) if ids else framing(s["text"])
            if probs:
                issues.append({"question": qd["question"][:120], "text": s["text"], "problems": probs})
            else:
                kept.append({"text": s["text"], "source_ids": ids})
        qs.append({"id": f"q{i + 1}", "category": str(qd.get("category") or "role")[:20],
                   "question": str(qd["question"])[:400], "why": str(qd.get("why") or "")[:300],
                   "answer": kept, "talking_points": [], "note": None})
    asks = []
    for a in draft.get("questions_to_ask") or []:
        if isinstance(a, dict) and str(a.get("question", "")).strip():
            probs = framing(a["question"])
            if probs:
                issues.append({"question": "(to ask) " + a["question"][:120], "text": a["question"], "problems": probs})
            else:
                asks.append({"question": str(a["question"])[:300], "why": str(a.get("why") or "")[:200]})
    return {"questions": qs, "questions_to_ask": asks}, {"sentences_checked": checked,
                                                         "sentences_removed": len(issues), "issues": issues}


def build(db: Session, app: Application, vp: dict[str, list[dict]], use_ai: bool = True) -> tuple[dict, str, dict]:
    ctx = gather(db, app, vp)
    base = deterministic(ctx, vp)
    method, qa = "deterministic", {"sentences_checked": 0, "sentences_removed": 0, "issues": [], "warnings": []}
    content = base
    if use_ai:
        try:
            draft, method_ai = ai_questions(ctx, vp)
            checked, rep = fact_check(draft, ctx, vp)
            if len(checked["questions"]) >= 5:
                # keep JobHunter's own skill/gap questions with talking points alongside the model's questions
                extra = [x for x in base["questions"] if x["category"] in ("gap",) or
                         (x["category"] == "role" and not x["talking_points"])]
                content = {"questions": checked["questions"] + extra,
                           "questions_to_ask": checked["questions_to_ask"] or base["questions_to_ask"]}
                method, qa = method_ai, {**rep, "warnings": []}
            else:
                qa["warnings"].append("The model's questions did not pass the fact check; used JobHunter's own set.")
        except Exception as e:  # unavailable model / malformed reply
            qa["warnings"].append(f"AI preparation unavailable ({str(e)[:140]}); questions with talking points from "
                                  "your verified facts instead.")
    for i, x in enumerate(content["questions"]):
        x["id"] = f"q{i + 1}"
    return {**ctx, **content}, method, qa


# ---------------------------------------------------------------- mock interview
FILLERS = re.compile(r"\b(um+|uh+|basically|literally|you know|kind of|sort of)\b", re.I)


def feedback(question: dict[str, Any], answer: str, vp: dict[str, list[dict]], analysis: dict) -> dict[str, Any]:
    """Offline review of a practice answer: length, structure, relevance, and claims not in your profile."""
    words = len(answer.split())
    lo = answer.lower()
    notes, good = [], []
    if words < 40:
        notes.append(f"Short answer ({words} words). Aim for about 80-200 words (one to two minutes spoken).")
    elif words > 300:
        notes.append(f"Long answer ({words} words). Try to make the point in under two minutes.")
    else:
        good.append(f"Good length ({words} words).")
    star = {"situation": r"\b(when|at [A-Z]|while|in my (role|job)|during)\b",
            "action": r"\bI (led|built|set up|called|created|reached|handled|organi[sz]ed|ran|managed|started|drove|"
                      r"researched|booked|qualified|negotiated|wrote|used)\b",
            "result": r"\b(result|as a result|so that|which led|increased|reduced|closed|won|booked|grew|achiev)"}
    hit = [k for k, rx in star.items() if re.search(rx, answer, re.I if k != "situation" else 0)]
    if question.get("category") == "behavioral" or "time you" in question.get("question", "").lower():
        miss = [k for k in star if k not in hit]
        if miss:
            notes.append("For a behavioural question use Situation → Task → Action → Result; missing: " + ", ".join(miss) + ".")
        else:
            good.append("Clear Situation-Action-Result structure.")
    if not re.search(r"\d", answer):
        notes.append("No concrete result. If you have a real, verifiable number (meetings booked, deals, %), say it.")
    req = [s for s in (analysis.get("required_skills") or []) if s.lower() in question.get("question", "").lower()]
    for s in req:
        (good if norm(s) in norm(answer) else notes).append(
            f"{'Mentions' if norm(s) in norm(answer) else 'Does not mention'} '{s}', which the question is about.")
    fill = FILLERS.findall(answer)
    if len(fill) >= 3:
        notes.append(f"Filler words ({len(fill)}): try pausing instead.")
    skills = [s.get("name", "") for s in vp.get("skill", [])]
    pnorm = norm(" ".join(_item_text(i) for c in vp.values() for i in c))
    unverified = [t for t in find_terms(answer, VOCAB) if norm(t) not in pnorm and t not in skills]
    if unverified:
        notes.append("You mention " + ", ".join(unverified[:5]) + " - not in your verified profile. Only claim it if it is true.")
    if " i " not in f" {lo} " and not lo.startswith("i "):
        notes.append("Speak about your own part ('I did…'), not only the team's.")
    return {"words": words, "strengths": good, "improvements": notes, "star": hit}


AI_FB_SYSTEM = ("You are an interview coach. Give honest, specific feedback on the candidate's practice answer. "
                "Do not invent facts about the candidate and do not write a new answer with made-up details. Return JSON only.")
AI_FB_PROMPT = """Question: {q}
Role: {title} at {company}
Candidate's answer:
<<<
{a}
>>>
Return JSON: {{"score": 1-5, "strengths": ["..."], "improvements": ["..."], "follow_up_question": "a likely follow-up"}}"""


def ai_feedback(question: str, answer: str, title: str, company: str) -> dict[str, Any]:
    from app.llm.router import complete
    res = complete("extraction", AI_FB_SYSTEM, AI_FB_PROMPT.format(q=question, a=answer[:4000], title=title,
                                                                    company=company), max_tokens=1200, expect_json=True)
    d = res.json()
    return {"score": d.get("score") if isinstance(d.get("score"), int) else None,
            "strengths": [str(x)[:300] for x in (d.get("strengths") or [])][:5],
            "improvements": [str(x)[:300] for x in (d.get("improvements") or [])][:6],
            "follow_up_question": str(d.get("follow_up_question") or "")[:300] or None,
            "model": f"{res.provider}:{res.model}"}
