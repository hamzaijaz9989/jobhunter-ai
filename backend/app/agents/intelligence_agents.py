"""Phase 9 agents: interview preparation, mock-interview coaching, career development, application analytics."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select

from app.agents.base import Agent, AgentContext, PermanentError
from app.core.logs import notify
from app.db import session_scope, utcnow
from app.models import Application, EmailMessage, InterviewPrep, Job, MockAttempt, ReplyDraft, Setting


class PrepIn(BaseModel):
    application_id: int
    trigger: str | None = None
    use_ai: bool = True


class PrepOut(BaseModel):
    prep_id: int
    generation_method: str
    questions: int
    sentences_removed: int
    warnings: list[str] = []


class InterviewPrepAgent(Agent):
    name = "interview_prep"
    title = "Interview Preparation Agent"
    responsibility = ("Activates when an application receives a response or interview invitation; prepares likely "
                      "questions with answers from your verified facts, technical and company-specific questions.")
    phase = 9
    input_model = PrepIn
    output_model = PrepOut

    def run(self, ctx: AgentContext, inp: PrepIn) -> PrepOut:  # type: ignore[override]
        from app.services import interview_prep as IP
        from app.services.profile import verified_profile

        with session_scope() as s:
            a = s.get(Application, inp.application_id)
            if not a:
                raise PermanentError("application not found")
            ok, why = IP.eligible(s, a)
            if not ok:
                raise PermanentError(why)
            vp = verified_profile(s)
            if not vp.get("experience"):
                raise PermanentError("Verify your experience in the Master Profile first.")
        ctx.raise_if_stopping()
        with session_scope() as s:
            a = s.get(Application, inp.application_id)
            content, method, qa = IP.build(s, a, vp, inp.use_ai)
            job = s.get(Job, a.job_id)
            version = (s.scalar(select(func.count()).select_from(InterviewPrep)
                                .where(InterviewPrep.application_id == a.id)) or 0) + 1
            p = InterviewPrep(application_id=a.id, version=version, trigger=inp.trigger, generation_method=method,
                              content=content, qa_report=qa, created_at=utcnow())
            s.add(p)
            s.flush()
            from app.services.applications import event
            event(s, a, "interview_prep", f"Interview preparation v{version} ready ({len(content['questions'])} questions)",
                  "agent", {"prep_id": p.id})
            pid, title, comp = p.id, job.title, job.company
        ctx.log(f"interview prep: {len(content['questions'])} questions, {qa['sentences_removed']} unsupported "
                "sentences removed", agent=self.name)
        notify("Interview preparation ready", f"{title} · {comp}", kind="interview", link=f"/interviews?app={inp.application_id}")
        return PrepOut(prep_id=pid, generation_method=method, questions=len(content["questions"]),
                       sentences_removed=qa["sentences_removed"], warnings=qa.get("warnings", []))


class MockIn(BaseModel):
    attempt_id: int


class MockOut(BaseModel):
    attempt_id: int
    model: str | None = None


class MockCoachAgent(Agent):
    name = "mock_coach"
    title = "Mock Interview Coach"
    responsibility = "Reviews a practice answer from the mock interview (optional model feedback; never invents facts)."
    phase = 9
    input_model = MockIn
    output_model = MockOut

    def run(self, ctx: AgentContext, inp: MockIn) -> MockOut:  # type: ignore[override]
        from app.services.interview_prep import ai_feedback
        with session_scope() as s:
            m = s.get(MockAttempt, inp.attempt_id)
            if not m:
                raise PermanentError("attempt not found")
            p = s.get(InterviewPrep, m.prep_id)
            q, ans, title, comp = m.question, m.answer, p.content["job"]["title"], p.content["job"]["company"]
        try:
            fb = ai_feedback(q, ans, title, comp)
        except Exception as e:
            fb = {"error": f"AI feedback unavailable ({str(e)[:160]})"}
        with session_scope() as s:
            s.get(MockAttempt, inp.attempt_id).ai_feedback = fb
        return MockOut(attempt_id=inp.attempt_id, model=fb.get("model"))


class CareerIn(BaseModel):
    days: int = 60


class CareerOut(BaseModel):
    recommendations: int
    method: str
    dropped_without_evidence: int = 0


class CareerDevelopmentAgent(Agent):
    name = "career_development"
    title = "Career Development Agent"
    responsibility = ("Finds frequently requested skills, experience gaps, certifications and projects from real "
                      "vacancies compared with your verified profile; every recommendation cites its evidence.")
    phase = 9
    input_model = CareerIn
    output_model = CareerOut

    def run(self, ctx: AgentContext, inp: CareerIn) -> CareerOut:  # type: ignore[override]
        from app.services import career as C
        from app.services.profile import verified_profile
        with session_scope() as s:
            vp = verified_profile(s)
            ev = C.evidence(s, vp, inp.days)
        ctx.raise_if_stopping()
        base = C.baseline_recommendations(ev)
        recs, method, dropped, warn = base, "deterministic", [], None
        if ev["jobs_analysed"] >= 3:
            try:
                recs, method, dropped = C.advice(ev, vp)
                if not recs:
                    recs, method = base, "deterministic"
            except Exception as e:
                warn = f"AI advice unavailable ({str(e)[:140]}); evidence-based recommendations only."
        with session_scope() as s:
            st = s.get(Setting, "career_advice") or Setting(key="career_advice", value={})
            st.value = {"generated_at": utcnow().isoformat(), "method": method, "recommendations": recs,
                        "dropped_without_evidence": dropped, "warning": warn, "jobs_analysed": ev["jobs_analysed"],
                        "window_days": inp.days}
            s.merge(st)
        ctx.log(f"career advice: {len(recs)} recommendations ({method}), {len(dropped)} dropped without evidence",
                agent=self.name)
        return CareerOut(recommendations=len(recs), method=method, dropped_without_evidence=len(dropped))


class _Empty(BaseModel):
    pass


class AnalyticsOut(BaseModel):
    submitted: int
    suggestions: list[str]


class ApplicationAnalyticsAgent(Agent):
    name = "application_analytics"
    title = "Application Analytics Agent"
    responsibility = ("Measures response and interview rates by resume version, cover letter, channel, marketplace, "
                      "job title, industry and your experiments; reports differences only with enough data.")
    phase = 9
    input_model = _Empty
    output_model = AnalyticsOut

    def run(self, ctx: AgentContext, inp: BaseModel) -> AnalyticsOut:  # type: ignore[override]
        from app.services.analytics import report
        with session_scope() as s:
            r: dict[str, Any] = report(s)
        return AnalyticsOut(submitted=r["totals"]["submitted"], suggestions=r["suggestions"])


class ReplyIn(BaseModel):
    draft_id: int


class ReplyOut(BaseModel):
    draft_id: int
    status: str
    message: str | None = None


class ReplySendAgent(Agent):
    name = "gmail_reply"
    title = "Recruiter Reply Sender"
    responsibility = ("Sends a reply you approved to the recruiter who wrote to you, in the same Gmail thread. "
                      "Never sends edited or unapproved text, never sends twice.")
    phase = 8
    input_model = ReplyIn
    output_model = ReplyOut

    def run(self, ctx: AgentContext, inp: ReplyIn) -> ReplyOut:  # type: ignore[override]
        from app.services import gmail as G
        from app.services import replies as R
        from app.services.applications import event

        with session_scope() as s:
            d = s.get(ReplyDraft, inp.draft_id)
            if not d:
                raise PermanentError("reply draft not found")
            if d.status == "sent":
                return ReplyOut(draft_id=d.id, status="sent", message="already sent")
            if d.status == "sending":  # interrupted mid-send earlier: never risk a second e-mail
                d.status, d.error = "failed", ("A previous send was interrupted. Check Gmail's Sent folder before "
                                               "sending again (approve again to retry).")
                d.approved_at = d.approval_snapshot = None
                return ReplyOut(draft_id=d.id, status="failed", message=d.error)
            if d.status != "approved" or d.approval_snapshot != R.snapshot(d):
                raise PermanentError("the reply is not approved in its current form")
            if R.placeholders(d.body):
                raise PermanentError("the reply still contains [placeholders]")
            m = s.get(EmailMessage, d.email_id)
            if d.to_addr.lower() != (m.from_addr or "").lower():
                raise PermanentError("recipient differs from the sender of the e-mail being answered")
            att = R.resume_attachment(s, s.get(Application, d.application_id) if d.application_id else None) \
                if d.attach_resume else None
            if d.attach_resume and not att:
                raise PermanentError("the resume to attach was not found")
            gmail_id, thread_id = m.gmail_id, m.thread_id
            to, subject, body, draft_id = d.to_addr, d.subject, d.body, d.gmail_draft_id
            d.status = "sending"
        ctx.raise_if_stopping()
        try:
            gm = G.Gmail()
            sender = G.connected().get("email")
            mime = G.build_mime(sender, to, subject, body, [att] if att else [])
            if gmail_id:
                try:  # threading header; the thread id alone also keeps it in the conversation
                    orig = G.parse_message(gm.raw_message(gmail_id)[0]).get("message_id")
                except Exception:  # noqa: BLE001
                    orig = None
                if orig:
                    mime["In-Reply-To"] = orig
                    mime["References"] = orig
            draft_id = gm.update_draft(draft_id, mime) if draft_id else gm.create_draft(mime, thread_id)
        except Exception as e:  # noqa: BLE001 - nothing sent yet
            with session_scope() as s:
                d = s.get(ReplyDraft, inp.draft_id)
                d.status, d.error, d.approved_at, d.approval_snapshot = "failed", f"Not sent: {str(e)[:200]}", None, None
            return ReplyOut(draft_id=inp.draft_id, status="failed", message=str(e)[:200])
        try:
            sent = gm.send_draft(draft_id)
        except Exception as e:  # noqa: BLE001 - outcome unknown
            with session_scope() as s:
                d = s.get(ReplyDraft, inp.draft_id)
                d.gmail_draft_id, d.status = draft_id, "failed"
                d.error = f"Send result unclear ({str(e)[:160]}). Check Gmail's Sent folder before trying again."
                d.approved_at = d.approval_snapshot = None
            return ReplyOut(draft_id=inp.draft_id, status="failed", message=str(e)[:200])
        with session_scope() as s:
            d = s.get(ReplyDraft, inp.draft_id)
            m = s.get(EmailMessage, d.email_id)
            d.status, d.sent_at, d.error = "sent", utcnow(), None
            d.gmail_draft_id, d.gmail_message_id = draft_id, sent.get("id")
            m.handled = True
            from sqlalchemy import select as _select
            out = s.scalar(_select(EmailMessage).where(EmailMessage.gmail_id == sent.get("id"))) if sent.get("id") else None
            if not out:  # an inbox sync may already have stored the sent message
                out = EmailMessage(gmail_id=sent.get("id"))
                s.add(out)
            out.thread_id, out.direction, out.from_addr = sent.get("threadId") or thread_id, "out", G.connected().get("email")
            out.to_addr, out.subject, out.body_text, out.sent_at = to, subject, body, utcnow()
            out.classification, out.application_id, out.company_id, out.handled = "reply", d.application_id, m.company_id, True
            if d.application_id:
                event(s, s.get(Application, d.application_id), "email", f"Reply sent to {to}: {subject}", "agent",
                      {"reply_id": d.id, "gmail_id": sent.get("id")})
            from app.core.logs import audit
            audit("agent:gmail_reply", "reply.sent", f"reply:{d.id}", {"to": to, "gmail_id": sent.get("id")}, db=s)
        notify("Reply sent", f"To {to}", kind="application", link="/inbox")
        return ReplyOut(draft_id=inp.draft_id, status="sent")


class ReplyDraftIn(BaseModel):
    draft_id: int
    base: str  # snapshot of the plain draft; if you edited it meanwhile, your text is kept


class ReplyDraftAgent(Agent):
    name = "reply_draft"
    title = "Recruiter Reply Writer"
    responsibility = ("Writes a reply to a recruiter e-mail from your verified facts and standard answers; every "
                      "sentence is fact-checked, open questions become [placeholders]. Never sends.")
    phase = 8
    input_model = ReplyDraftIn
    output_model = ReplyOut

    def run(self, ctx: AgentContext, inp: ReplyDraftIn) -> ReplyOut:  # type: ignore[override]
        from app.services import replies as R
        from app.services.profile import verified_profile
        with session_scope() as s:
            d = s.get(ReplyDraft, inp.draft_id)
            if not d or d.status != "draft":
                return ReplyOut(draft_id=inp.draft_id, status="skipped", message="draft no longer open")
            m = s.get(EmailMessage, d.email_id)
            data = R.build(s, m, verified_profile(s), use_ai=True)
        with session_scope() as s:
            d = s.get(ReplyDraft, inp.draft_id)
            if d.status != "draft" or R.snapshot(d) != inp.base:  # you edited it meanwhile: keep your text
                d.qa_report = {**(d.qa_report or {}), "ai_pending": False}
                return ReplyOut(draft_id=d.id, status="skipped", message="you edited the draft; kept your text")
            if data["generation_method"] == "template":  # AI unavailable: keep the plain draft, show why
                d.qa_report = {**data["qa_report"], "ai_pending": False}
                return ReplyOut(draft_id=d.id, status="plain", message="; ".join(data["qa_report"].get("warnings", [])))
            for k, v in data.items():
                setattr(d, k, v)
        return ReplyOut(draft_id=inp.draft_id, status="drafted")
