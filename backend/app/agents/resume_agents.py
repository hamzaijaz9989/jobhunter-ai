"""Resume Architect Agent and Quality Assurance & Risk Agent.

Resume Architect
  Input : job_id (optional - none = general resume), template, language, use_ai
  Steps : verified profile snapshot -> vacancy analysis (cached on the job) -> relevance-ranked
          assembly -> optional LLM tailoring -> QA fact-check (reverts unsupported text)
          -> render DOCX + PDF (immutable, unique filenames) -> ATS check on the rendered files
          -> library record traceable to the vacancy and to the profile version (hash).
  Errors: profile not verified enough / unknown job / bad template -> permanent;
          LLM unavailable -> deterministic tailoring (reported in generation_method).

QA & Risk
  Input : resume_id
  Output: re-check of a stored resume against the CURRENT verified profile (detects facts
          that were later rejected or edited). Never modifies the immutable files.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.agents.base import Agent, AgentContext, PermanentError
from app.config import get_settings
from app.core.logs import notify
from app.db import session_scope, utcnow
from app.services.companies import risk_gate
from app.models import Job, Resume
from app.services.ats import ats_check
from app.services.jd_analysis import analyze, detect_language
from app.services.profile import verified_profile
from app.services.render import TEMPLATES, render_docx, render_pdf
from app.services.resume_builder import assemble, llm_tailor, profile_hash, structured_only
from app.services.resume_qa import check_sentence, fact_check



def _resume_text(content: dict) -> str:
    """The prose of a resume (summary + bullets) for proofreading; names/dates/skills lists are facts, not prose."""
    parts = [content["summary"]["text"]] if content.get("summary") else []
    for sec in ("experience", "projects"):
        for e in content.get(sec, []):
            parts += [b["text"].rstrip(".") + "." for b in e.get("bullets", [])]
    return " ".join(parts)


class ResumeIn(BaseModel):
    job_id: int | None = None
    template: str = "modern"
    language: str | None = Field(default=None, pattern="^(en|de)$")
    use_ai: bool = True
    parent_id: int | None = None


class ResumeOut(BaseModel):
    resume_id: int
    filename_base: str
    generation_method: str
    ats_score: int
    qa_issues_found: int
    tailored_sentences_reverted: int
    warnings: list[str] = []


def _slug(s: str, n: int = 40) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", s or "").strip("-")
    return s[:n] or "x"


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class ResumeArchitectAgent(Agent):
    name = "resume_architect"
    title = "Resume Architect Agent"
    responsibility = ("Builds tailored, ATS-readable DOCX/PDF resumes from verified profile facts only, "
                      "runs QA fact-checking and ATS checks, and files them in the resume library.")
    phase = 3
    input_model = ResumeIn
    output_model = ResumeOut

    def run(self, ctx: AgentContext, inp: ResumeIn) -> ResumeOut:  # type: ignore[override]
        if inp.template not in TEMPLATES:
            raise PermanentError(f"unknown template '{inp.template}'")
        tpl = TEMPLATES[inp.template]
        with session_scope() as s:
            vp = verified_profile(s)
            job = s.get(Job, inp.job_id) if inp.job_id else None
            if inp.job_id and not job:
                raise PermanentError(f"job {inp.job_id} not found")
            jobd = ({"id": job.id, "title": job.title, "company": job.company, "description": job.description,
                     "analysis": job.analysis, "language": job.language,
                     "gate": risk_gate(job)} if job else None)
        full_vp = vp
        vp, skipped = structured_only(vp)
        if not any(vp[c] for c in ("experience", "education", "skill", "project")):
            raise PermanentError("No verified experience, education, skills or projects yet. "
                                 "Verify facts in Master Professional Profile first.")
        if not any(p.get("field") == "name" for p in vp["personal"]):
            raise PermanentError("Your name is not a verified profile fact yet (Profile -> add/verify 'name').")
        warnings: list[str] = [f"Skipped verified-but-unstructured fact ({s}) - edit it in your profile to include it."
                               for s in skipped]

        analysis = None
        if jobd and not jobd["gate"]["allowed"]:
            raise PermanentError("This vacancy is assessed as HIGH RISK (" + "; ".join(jobd["gate"]["reasons"]) +
                                 "). Review the warning on the vacancy and confirm it before preparing documents.")
        if jobd and len((jobd["description"] or "").strip()) < 50:
            raise PermanentError("This vacancy has no description yet. Paste the full job text on the job first "
                                 "(alert-email imports only contain the title and link).")
        if jobd:
            analysis = jobd["analysis"]
            if not analysis:
                analysis = analyze(jobd["title"], jobd["description"], [x.get("name", "") for x in vp["skill"]])
                with session_scope() as s:
                    j = s.get(Job, jobd["id"])
                    j.analysis, j.language = analysis, analysis["language"]
            ctx.log(f"vacancy analysed ({analysis['method']}): {len(analysis['required_skills'])} required skills",
                    agent=self.name)
        lang = inp.language or (analysis or {}).get("language") or (detect_language(jobd["description"]) if jobd else "en")
        ctx.raise_if_stopping()

        content = assemble(vp, analysis, lang)
        method = "deterministic"
        if inp.use_ai and jobd:
            try:
                content, model = llm_tailor(content, vp, jobd, analysis or {})
                method = f"ai:{model}"
            except Exception as e:  # LLMUnavailable, bad JSON, provider error
                warnings.append(f"AI tailoring unavailable ({str(e)[:140]}); used deterministic relevance ranking "
                                "of your verified bullet points.")
        elif inp.use_ai:
            warnings.append("No target vacancy: general resume built from verified facts without AI rewriting.")
        ctx.raise_if_stopping()

        content, qa = fact_check(content, vp, (analysis or {}).get("keywords"))
        ctx.log(f"QA: {qa['sentences_checked']} sentences checked, {qa['tailored_sentences_reverted']} reverted",
                agent=self.name, level="warning" if qa["issues_found"] else "info")
        for e in content.get("experience", []):
            e.pop("original_bullets", None)

        # immutable, unique, traceable filenames
        with session_scope() as s:
            q = select(func.count()).select_from(Resume).where(
                Resume.job_id == inp.job_id if inp.job_id else Resume.job_id.is_(None))
            version = (s.scalar(q) or 0) + 1
        name = content["header"].get("name", "resume")
        stamp = utcnow().strftime("%Y%m%d-%H%M%S")
        target = f"{_slug(jobd['company'], 30)}_{_slug(jobd['title'], 40)}" if jobd else "General"
        base = f"{_slug(name, 30)}_{target}_{tpl.key}_v{version}_{stamp}"
        out_dir = get_settings().documents_dir / "resumes" / (f"job-{inp.job_id}" if inp.job_id else "general")
        out_dir.mkdir(parents=True, exist_ok=True)
        docx_p, pdf_p = out_dir / f"{base}.docx", out_dir / f"{base}.pdf"
        if docx_p.exists() or pdf_p.exists():
            raise PermanentError("refusing to overwrite an existing resume file")
        render_docx(content, tpl, docx_p)
        render_pdf(content, tpl, pdf_p)
        ctx.save_checkpoint(rendered=base)

        ats = ats_check(pdf_p, docx_p, content, analysis, [x.get("name", "") for x in vp["skill"]])
        from app.services import proofread
        proof = proofread.check(_resume_text(content), lang, use_ai=inp.use_ai and bool(jobd))
        warnings += proofread.warnings(proof)
        with session_scope() as s:
            r = Resume(job_id=inp.job_id, parent_id=inp.parent_id, version=version, template=tpl.key, language=lang,
                       filename_base=base, content=content, profile_hash=profile_hash(full_vp),
                       docx_path=str(docx_p), pdf_path=str(pdf_p), docx_sha256=_sha(docx_p), pdf_sha256=_sha(pdf_p),
                       generation_method=method, ats_report=ats, qa_report={**qa, "warnings": qa["warnings"] + warnings, "proofreading": proof},
                       ats_score=ats["score"], qa_passed=qa["passed"])
            s.add(r)
            s.flush()
            rid = r.id
        notify(f"Resume ready: {target.replace('_', ' · ')}", f"ATS {ats['score']}/100 · {tpl.label} · v{version}",
               kind="resume", link="/resumes")
        return ResumeOut(resume_id=rid, filename_base=base, generation_method=method, ats_score=ats["score"],
                         qa_issues_found=qa["issues_found"], tailored_sentences_reverted=qa["tailored_sentences_reverted"],
                         warnings=warnings + qa["warnings"])

    def validate_output(self, out: ResumeOut) -> list[str]:  # type: ignore[override]
        with session_scope() as s:
            r = s.get(Resume, out.resume_id)
            if not r or not Path(r.pdf_path or "").exists() or not Path(r.docx_path or "").exists():
                return ["generated files missing"]
        return []


class QAIn(BaseModel):
    resume_id: int


class QAOut(BaseModel):
    resume_id: int
    still_supported: bool
    stale: list[dict]


class QARiskAgent(Agent):
    name = "qa_risk"
    title = "Quality Assurance and Risk Agent"
    responsibility = ("Fact-checks generated documents against the verified profile (numbers, skills, names, "
                      "citations); flags resumes whose facts were later rejected or changed.")
    phase = 3
    input_model = QAIn
    output_model = QAOut

    def run(self, ctx: AgentContext, inp: QAIn) -> QAOut:  # type: ignore[override]
        with session_scope() as s:
            r = s.get(Resume, inp.resume_id)
            if not r:
                raise PermanentError("resume not found")
            content = r.content
            vp = verified_profile(s)
        items = {i["id"]: i for cat in vp.values() for i in cat}
        skills = [x.get("name", "") for x in vp["skill"]]
        from app.services.profile import norm
        from app.services.resume_qa import _item_text

        pnorm = norm(" ".join(_item_text(i) for i in items.values()))
        allowed = {str(content["years_experience"])} if content.get("years_experience") else set()
        stale = []
        sentences = ([("summary", content["summary"])] if content.get("summary") else []) + \
            [(f"experience #{e['item_id']}", b) for e in content.get("experience", []) for b in e["bullets"]]
        for where, b in sentences:
            probs = check_sentence(b["text"], b.get("source_ids", []), items, skills, pnorm, allowed)
            if probs:
                stale.append({"location": where, "text": b["text"], "problems": probs})
        for e in content.get("experience", []):
            if e["item_id"] not in items:
                stale.append({"location": "experience", "text": e.get("title"), "problems": ["role no longer verified"]})
        with session_scope() as s:
            r = s.get(Resume, inp.resume_id)
            r.qa_report = {**(r.qa_report or {}), "recheck": {"at": utcnow().isoformat(), "stale": stale}}
            if stale:
                r.qa_passed = False
        return QAOut(resume_id=inp.resume_id, still_supported=not stale, stale=stale)
