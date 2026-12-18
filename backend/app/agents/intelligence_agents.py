"""Phase 9 agents: interview preparation, mock-interview coaching, career development, application analytics."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, select

from app.agents.base import Agent, AgentContext, PermanentError
from app.core.logs import notify
from app.db import session_scope, utcnow
from app.models import Application, InterviewPrep, Job, MockAttempt, Setting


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
