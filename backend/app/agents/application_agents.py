"""Phase 6 agents: Cover Letter, Application (prepare / submit), Gmail Intelligence.

Application Agent
  prepare: resume + cover letter (generated from verified facts if missing) -> by channel:
           employer form: open the form in JobHunter's browser, read every field, plan values, fill a preview
             (NOT submitted), screenshot -> awaiting your approval;
           e-mail: recipient from the vacancy / a reply / you, short cover e-mail, Gmail draft + .eml -> awaiting approval;
           marketplace / manual: documents ready, you apply yourself -> "manual_ready".
  submit : only with a recorded approval whose frozen snapshot still matches; re-checks risk gate and
           recipient; never runs twice (a crash mid-submit becomes "submission_unclear", never a retry).
           Result is recorded with evidence; no confirmation -> "submission_unclear", not "submitted".
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.agents.base import Agent, AgentContext, PermanentError
from app.config import get_settings
from app.core.logs import audit, notify
from app.db import session_scope, utcnow
from app.models import Application, Company, CoverLetter, EmailMessage, Job, SavedAnswer
from app.services import applications as A
from app.services import cover_letter as CL
from app.services.companies import risk_gate
from app.services.jd_analysis import analyze, detect_language
from app.services.profile import verified_profile


# ================================================================ cover letter
class CoverIn(BaseModel):
    job_id: int
    language: str | None = Field(default=None, pattern="^(en|de)$")
    use_ai: bool = True


class CoverOut(BaseModel):
    cover_letter_id: int
    generation_method: str
    sentences_removed: int
    warnings: list[str] = []


def generate_cover_letter(ctx: AgentContext, agent: str, inp: CoverIn) -> CoverOut:
    with session_scope() as s:
        job = s.get(Job, inp.job_id)
        if not job:
            raise PermanentError(f"job {inp.job_id} not found")
        gate = risk_gate(job)
        if not gate["allowed"]:
            raise PermanentError("This vacancy is assessed as HIGH RISK. Review the warning on the vacancy first.")
        if len((job.description or "").strip()) < 50:
            raise PermanentError("This vacancy has no description yet. Paste the full job text on the vacancy first.")
        jobd = {"id": job.id, "title": job.title, "company": job.company, "description": job.description}
        analysis, vp = job.analysis, verified_profile(s)
    if not CL._name(vp):
        raise PermanentError("Your name is not a verified profile fact yet (Profile -> add/verify 'name').")
    if not analysis:
        analysis = analyze(jobd["title"], jobd["description"], [x.get("name", "") for x in vp["skill"]])
        with session_scope() as s:
            j = s.get(Job, jobd["id"])
            j.analysis, j.language = analysis, analysis["language"]
    lang = inp.language or analysis.get("language") or detect_language(jobd["description"])
    lang = lang if lang in CL.T else "en"
    warnings, method = [], "deterministic"
    content = None
    if inp.use_ai:
        try:
            draft, model = CL.ai_draft(vp, jobd, analysis, lang)
            content, rep = CL.qa(draft, vp, jobd)
            if sum(1 for p in content["paragraphs"] for x in p if x["source_ids"]) < 2:
                warnings.append("AI draft had too few supported sentences after fact-checking; used the fact-based template.")
                content = None
            else:
                method = f"ai:{model}"
        except Exception as e:  # LLMUnavailable / bad JSON
            warnings.append(f"AI writing unavailable ({str(e)[:140]}); used the fact-based template.")
    if content is None:
        content, rep = CL.qa(CL.deterministic(vp, jobd, analysis, lang), vp, jobd)
    ctx.log(f"cover letter QA: {rep['sentences_checked']} sentences, {rep['sentences_removed']} removed", agent=agent)
    final = CL.finalize(content, vp, jobd, lang)
    from app.services import proofread
    proof = proofread.check(CL.plain_text(final), lang, use_ai=inp.use_ai)
    warnings += proofread.warnings(proof)
    ctx.log(f"proofreading: {len(proof['mechanical']) + len(proof['ai'])} finding(s)", agent=agent)
    with session_scope() as s:
        version = (s.scalar(select(func.count()).select_from(CoverLetter).where(CoverLetter.job_id == jobd["id"])) or 0) + 1
    base = (f"{CL.safe_filename(final['name'], 30)}_CoverLetter_{CL.safe_filename(jobd['company'], 30)}_"
            f"{CL.safe_filename(jobd['title'], 40)}_v{version}_{utcnow().strftime('%Y%m%d-%H%M%S')}")
    out = get_settings().documents_dir / "cover-letters" / f"job-{jobd['id']}"
    out.mkdir(parents=True, exist_ok=True)
    docx_p, pdf_p = out / f"{base}.docx", out / f"{base}.pdf"
    if docx_p.exists() or pdf_p.exists():
        raise PermanentError("refusing to overwrite an existing cover letter file")
    CL.render(final, docx_p, pdf_p)
    import hashlib

    with session_scope() as s:
        c = CoverLetter(job_id=jobd["id"], version=version, language=lang, filename_base=base, content=final,
                        text=CL.plain_text(final), docx_path=str(docx_p), pdf_path=str(pdf_p),
                        pdf_sha256=hashlib.sha256(pdf_p.read_bytes()).hexdigest(), generation_method=method,
                        qa_report={**rep, "warnings": warnings, "proofreading": proof})
        s.add(c)
        s.flush()
        cid = c.id
    return CoverOut(cover_letter_id=cid, generation_method=method, sentences_removed=rep["sentences_removed"],
                    warnings=warnings)


class CoverLetterAgent(Agent):
    name = "cover_letter"
    title = "Cover Letter Agent"
    responsibility = ("Writes cover letters (DOCX/PDF) from verified profile facts only; every factual sentence "
                      "cites its source and unsupported sentences are removed.")
    phase = 6
    input_model = CoverIn
    output_model = CoverOut

    def run(self, ctx: AgentContext, inp: CoverIn) -> CoverOut:  # type: ignore[override]
        return generate_cover_letter(ctx, self.name, inp)


# ================================================================ application
class AppIn(BaseModel):
    application_id: int
    action: Literal["prepare", "submit"]


class AppOut(BaseModel):
    application_id: int
    status: str
    message: str = ""


class ApplicationAgent(Agent):
    name = "application"
    title = "Application Agent"
    responsibility = ("Prepares applications (documents, employer form filled as a preview, e-mail drafts) and "
                      "submits only after your explicit approval; records the real result with evidence.")
    phase = 6
    requires_approval = True
    exclusive_group = "applications"
    input_model = AppIn
    output_model = AppOut

    def run(self, ctx: AgentContext, inp: AppIn) -> AppOut:  # type: ignore[override]
        return self._prepare(ctx, inp.application_id) if inp.action == "prepare" else self._submit(ctx, inp.application_id)

    # ------------------------------------------------------------ prepare
    def _needs_you(self, app_id: int, reason: str) -> AppOut:
        with session_scope() as s:
            a = s.get(Application, app_id)
            a.needs_you_reason = reason
            A.mark(s, a, "needs_you", reason)
        notify("Application needs you", reason[:180], kind="warning", link=f"/applications?id={app_id}")
        return AppOut(application_id=app_id, status="needs_you", message=reason)

    def _prepare(self, ctx: AgentContext, app_id: int) -> AppOut:
        from app.agents.resume_agents import ResumeArchitectAgent, ResumeIn

        with session_scope() as s:
            a = s.get(Application, app_id)
            if not a:
                raise PermanentError("application not found")
            if a.status in A.SENT or a.status in ("withdrawn", "submitting"):
                raise PermanentError(f"application is already {a.status}")
            job = s.get(Job, a.job_id)
            if not risk_gate(job)["allowed"]:
                raise PermanentError("High-risk vacancy: review the warning on the vacancy before preparing an application.")
            A.mark(s, a, "preparing", "preparing documents")
            a.needs_you_reason, a.error = None, None
            job_id, method, url = job.id, a.method, a.target_url
            # preparing (again) attaches the NEWEST CV and cover letter made for this vacancy
            resume_id = (r.id if (r := A.latest_resume(s, job_id)) else None) or a.resume_id
            cover_id = (c.id if (c := A.latest_cover(s, job_id)) else None) or a.cover_letter_id
        if not resume_id:
            ctx.log("no resume for this vacancy yet - generating one", agent=self.name)
            resume_id = ResumeArchitectAgent().run(ctx, ResumeIn(job_id=job_id)).resume_id  # type: ignore[attr-defined]
        if not cover_id:
            ctx.log("no cover letter yet - generating one", agent=self.name)
            cover_id = generate_cover_letter(ctx, self.name, CoverIn(job_id=job_id)).cover_letter_id
        ctx.raise_if_stopping()
        with session_scope() as s:
            a = s.get(Application, app_id)
            a.resume_id, a.cover_letter_id = resume_id, cover_id
            a.documents = A.documents(s, a)
            A.event(s, a, "documents", "Resume and cover letter attached", details={"resume_id": resume_id,
                                                                                    "cover_letter_id": cover_id})
        if method == "employer_form":
            return self._prepare_form(ctx, app_id, url)
        if method == "email":
            return self._prepare_email(ctx, app_id)
        with session_scope() as s:
            a = s.get(Application, app_id)
            A.mark(s, a, "manual_ready", "documents ready - apply on the website yourself, then confirm it here")
        return AppOut(application_id=app_id, status="manual_ready")

    def _prepare_form(self, ctx: AgentContext, app_id: int, url: str | None) -> AppOut:
        from app.services.browser import BrowserUnavailable, HandOver, browser
        from app.services.form_fill import plan, readiness

        try:
            A.check_target("employer_form", url)
        except ValueError as e:
            return self._needs_you(app_id, str(e))
        with session_scope() as s:
            a = s.get(Application, app_id)
            vp = verified_profile(s)
            answers = [{"id": x.id, "keywords": x.keywords, "answer": x.answer} for x in s.scalars(select(SavedAnswer))]
            docs = {d["kind"]: d for d in A.documents(s, a)}
            cover = s.get(CoverLetter, a.cover_letter_id)
            previous = a.fields
        shot = A.app_dir(app_id) / f"form-preview-{utcnow().strftime('%Y%m%d-%H%M%S')}.png"
        try:
            first = browser().inspect_and_fill(url, None, shot)  # type: ignore[arg-type]
            planned = plan(first["fields"], vp, answers, resume=docs.get("resume"),
                           cover={"id": cover.id, "text": cover.text, "path": cover.pdf_path} if cover else None,
                           previous=previous)
            filled = browser().inspect_and_fill(url, planned, shot, expected_fp=first["fingerprint"])  # type: ignore[arg-type]
        except HandOver as h:
            return self._needs_you(app_id, str(h))
        except BrowserUnavailable as e:
            return self._needs_you(app_id, f"JobHunter's browser could not start: {e}")
        open_items = readiness(planned)
        with session_scope() as s:
            a = s.get(Application, app_id)
            a.fields, a.form_fingerprint, a.screenshot_path = planned, first["fingerprint"], filled.get("screenshot")
            A.mark(s, a, "awaiting_approval",
                   f"form read: {len(planned)} fields, {sum(1 for p in planned if p['status'] == 'filled')} filled, "
                   f"{len(open_items)} need you", details={"captcha": first["state"]["captcha"], "url": first["state"]["url"]})
        notify("Application ready for your review", f"{len(open_items)} item(s) need your answer" if open_items else
               "Check the filled form and approve", kind="approval", link=f"/applications?id={app_id}")
        return AppOut(application_id=app_id, status="awaiting_approval", message=f"{len(open_items)} open items")

    def _prepare_email(self, ctx: AgentContext, app_id: int) -> AppOut:
        from app.services import gmail as G

        with session_scope() as s:
            a = s.get(Application, app_id)
            job = s.get(Job, a.job_id)
            vp = verified_profile(s)
            if not a.recipient:
                found = A.recipients_in_vacancy(job)
                if found:
                    a.recipient, a.recipient_source = found[0], "vacancy"
                    if len(found) > 1:
                        A.event(s, a, "note", f"Other addresses in the vacancy: {', '.join(found[1:])}")
            if not a.email_subject or not a.email_body:
                subj, body = A.email_text(job, CL._name(vp), job.language or "en")
                a.email_subject, a.email_body = a.email_subject or subj, a.email_body or body
            has_recipient = bool(a.recipient)
        if not has_recipient:
            return self._needs_you(app_id, "No e-mail address in the vacancy. Enter the recipient and where you got it.")
        mime, eml = self._mime(app_id)
        draft_note = "Gmail not connected - the e-mail is saved as .eml for you"
        if G.connected()["connected"]:
            try:
                with session_scope() as s:
                    a = s.get(Application, app_id)
                    old = a.gmail_draft_id
                did = G.Gmail().update_draft(old, mime) if old else G.Gmail().create_draft(mime)
                with session_scope() as s:
                    s.get(Application, app_id).gmail_draft_id = did
                draft_note = "Gmail draft created (not sent)"
            except (G.GmailError, G.GmailNotConnected) as e:
                draft_note = f"Gmail draft failed: {str(e)[:160]}"
        with session_scope() as s:
            a = s.get(Application, app_id)
            A.mark(s, a, "awaiting_approval", draft_note, details={"eml": str(eml)})
        notify("Application e-mail ready for your review", draft_note, kind="approval", link=f"/applications?id={app_id}")
        return AppOut(application_id=app_id, status="awaiting_approval", message=draft_note)

    def _mime(self, app_id: int):
        from app.services import gmail as G

        with session_scope() as s:
            a = s.get(Application, app_id)
            docs = A.documents(s, a)
            sender = G.connected().get("email")
            mime = G.build_mime(sender, a.recipient, a.email_subject, a.email_body,
                                [(Path(d["path"]), d["name"]) for d in docs])
        eml = A.app_dir(app_id) / "application-email.eml"
        eml.write_bytes(mime.as_bytes())
        return mime, eml

    # ------------------------------------------------------------ submit
    def _submit(self, ctx: AgentContext, app_id: int) -> AppOut:
        with session_scope() as s:
            a = s.get(Application, app_id)
            if not a:
                raise PermanentError("application not found")
            if a.status == "submitting":  # interrupted earlier: never submit twice
                A.mark(s, a, "submission_unclear", "a previous submission attempt was interrupted - check whether it "
                                                   "went through before trying again")
                return AppOut(application_id=app_id, status="submission_unclear")
            if a.status != "approved" or not a.approved_at or not a.approval_snapshot:
                raise PermanentError("not approved - JobHunter submits only after your explicit approval")
            job = s.get(Job, a.job_id)
            refusal = None
            if A.snapshot_hash(A.snapshot(s, a)) != a.approval_snapshot.get("hash"):
                A.void_approval(s, a, "content changed after approval")
                refusal = "The application changed after you approved it. Review and approve again."
            elif probs := A.approval_problems(s, a, job):
                A.void_approval(s, a, "; ".join(probs))
                refusal = "Cannot submit: " + "; ".join(probs)
            if refusal:
                s.commit()  # keep the voided approval; the error below must not roll it back
                raise PermanentError(refusal)
            A.mark(s, a, "submitting", f"submitting via {a.method}")
            method = a.method
            audit("agent:application", "application.submit_started", f"application:{app_id}",
                  {"method": method, "target": a.target_url, "recipient": a.recipient}, db=s)
        return self._submit_form(app_id) if method == "employer_form" else self._submit_email(app_id)

    def _submit_form(self, app_id: int) -> AppOut:
        from app.services.browser import BrowserUnavailable, HandOver, SubmitUncertain, browser

        with session_scope() as s:
            a = s.get(Application, app_id)
            url, fields, fp = a.target_url, a.fields, a.form_fingerprint
        d = A.app_dir(app_id)
        stamp = utcnow().strftime("%Y%m%d-%H%M%S")
        try:
            res = browser().inspect_and_fill(url, fields, d / f"form-submitted-{stamp}.png", submit=True,  # type: ignore[arg-type]
                                             expected_fp=fp, result_shot=d / f"result-{stamp}.png")
        except (HandOver, BrowserUnavailable) as h:
            with session_scope() as s:
                a = s.get(Application, app_id)
                a.needs_you_reason = str(h)
                A.mark(s, a, "needs_you", str(h))
            notify("Application needs you", str(h)[:180], kind="warning", link=f"/applications?id={app_id}")
            return AppOut(application_id=app_id, status="needs_you", message=str(h))
        except SubmitUncertain as e:
            with session_scope() as s:
                A.mark(s, s.get(Application, app_id), "submission_unclear", f"{e} - check the JobHunter window and your "
                                                                             "e-mail before doing anything else")
            notify("Application result unclear", str(e)[:180], kind="warning", link=f"/applications?id={app_id}")
            return AppOut(application_id=app_id, status="submission_unclear", message=str(e))
        except Exception as e:  # noqa: BLE001 - failed before anything was sent
            msg = f"Submission did not start ({type(e).__name__}: {str(e)[:160]}). Nothing was sent; approve again to retry."
            with session_scope() as s:
                a = s.get(Application, app_id)
                a.needs_you_reason = msg
                a.approved_at, a.approval_snapshot = None, None  # a retry needs a fresh approval
                A.mark(s, a, "needs_you", msg)
            notify("Application needs you", msg[:180], kind="warning", link=f"/applications?id={app_id}")
            return AppOut(application_id=app_id, status="needs_you", message=msg)
        r = res["result"]
        with session_scope() as s:
            a = s.get(Application, app_id)
            a.result_screenshot_path = str(d / f"result-{stamp}.png")
            a.screenshot_path = res.get("screenshot") or a.screenshot_path
            if r["confirmation"]:
                a.submitted_at = utcnow()
                a.submission_evidence = {"type": "confirmation_page", "text": r["confirmation"], "url": r["url_after"],
                                         "screenshot": a.result_screenshot_path}
                A.mark(s, a, "submitted", "the employer's page confirmed the application", details=r)
                status, msg = "submitted", r["confirmation"][:200]
            elif r["errors"] and r["form_still_there"]:
                a.needs_you_reason = "The form reported problems: " + " | ".join(r["errors"])[:600]
                A.mark(s, a, "needs_you", a.needs_you_reason, details=r)
                status, msg = "needs_you", a.needs_you_reason
            elif r["new_step"]:
                a.needs_you_reason = ("The form continued with another step. Finish it in the JobHunter browser window, "
                                      "then click “I submitted it”.")
                A.mark(s, a, "needs_you", a.needs_you_reason, details=r)
                status, msg = "needs_you", a.needs_you_reason
            else:
                A.mark(s, a, "submission_unclear", "the page did not confirm the application - check the screenshot and "
                                                   "your e-mail before treating it as sent", details=r)
                status, msg = "submission_unclear", "no confirmation shown"
            audit("agent:application", "application.submit_result", f"application:{app_id}", {"status": status}, db=s)
        notify(f"Application {status.replace('_', ' ')}", msg, kind="application", link=f"/applications?id={app_id}")
        return AppOut(application_id=app_id, status=status, message=msg)

    def _submit_email(self, app_id: int) -> AppOut:
        from app.services import gmail as G

        mime, _ = self._mime(app_id)
        try:
            gm = G.Gmail()
            with session_scope() as s:
                did = s.get(Application, app_id).gmail_draft_id
            did = gm.update_draft(did, mime) if did else gm.create_draft(mime)
            sent = gm.send_draft(did)
        except (G.GmailNotConnected, G.GmailError) as e:
            with session_scope() as s:
                a = s.get(Application, app_id)
                a.needs_you_reason = (f"Not sent: {str(e)[:200]}. Connect Gmail and approve again, or send the prepared "
                                      ".eml yourself and click “I submitted it”.")
                A.mark(s, a, "needs_you", a.needs_you_reason)
            return AppOut(application_id=app_id, status="needs_you", message=str(e)[:200])
        with session_scope() as s:
            a = s.get(Application, app_id)
            a.gmail_draft_id, a.gmail_message_id, a.submitted_at = did, sent.get("id"), utcnow()
            a.submission_evidence = {"type": "gmail_sent", "message_id": sent.get("id"), "thread_id": sent.get("threadId"),
                                     "labels": sent.get("labelIds", [])}
            out = s.scalar(select(EmailMessage).where(EmailMessage.gmail_id == sent.get("id"))) if sent.get("id") else None
            if not out:  # an inbox sync may already have stored the sent message
                out = EmailMessage(gmail_id=sent.get("id"))
                s.add(out)
            out.thread_id, out.direction, out.from_addr = sent.get("threadId"), "out", G.connected().get("email")
            out.to_addr, out.subject, out.body_text, out.sent_at = a.recipient, a.email_subject, a.email_body, utcnow()
            out.classification, out.application_id, out.company_id, out.handled = "application", a.id, a.company_id, True
            to = a.recipient
            A.mark(s, a, "submitted", f"e-mail sent to {to} (Gmail id {sent.get('id')})")
            audit("agent:application", "application.email_sent", f"application:{app_id}",
                  {"to": to, "gmail_id": sent.get("id")}, db=s)
        notify("Application sent", f"E-mail to {to}", kind="application", link=f"/applications?id={app_id}")
        return AppOut(application_id=app_id, status="submitted")


# ================================================================ gmail intelligence
class GmailIn(BaseModel):
    days: int = Field(default=14, ge=1, le=90)
    max_messages: int = Field(default=100, ge=1, le=500)


class GmailOut(BaseModel):
    fetched: int
    stored: int
    by_class: dict[str, int]
    linked: int
    jobs_imported: int
    status_changes: int


class GmailIntelligenceAgent(Agent):
    name = "gmail_intelligence"
    title = "Gmail Intelligence Agent"
    responsibility = ("Reads recruiter replies and job-alert e-mails (read-only), classifies them, links them to "
                      "applications and imports alert vacancies. Never sends anything.")
    phase = 8
    exclusive_group = "gmail"
    input_model = GmailIn
    output_model = GmailOut

    def run(self, ctx: AgentContext, inp: GmailIn) -> GmailOut:  # type: ignore[override]
        from app.api.jobs_api import _score_inline
        from app.services import gmail as G
        from app.services.alert_import import NoListings, import_alert_bytes
        from app.services.inbox import apply_effect, classify, link
        from app.services.marketplaces import all_alert_senders

        if not G.connected()["connected"]:
            raise PermanentError("Gmail is not connected (Settings → Gmail).")
        with session_scope() as s:
            senders = all_alert_senders(s)
            domains = sorted({c.domain for c in s.scalars(
                select(Company).join(Application, Application.company_id == Company.id)) if c.domain})
        terms = ("bewerbung OR application OR interview OR vorstellungsgespräch OR einladung OR absage OR "
                 "\"your application\" OR \"ihre bewerbung\"")
        froms = " OR ".join(f"from:{d}" for d in senders + domains)
        q = f"newer_than:{inp.days}d -in:sent -in:drafts ({froms + ' OR ' if froms else ''}{terms})"
        gm = G.Gmail()
        try:
            ids = gm.search(q, inp.max_messages)
        except G.GmailNotConnected as e:
            raise PermanentError(str(e)) from e
        done = set(ctx.checkpoint.get("done", []))
        with session_scope() as s:
            known = set(s.scalars(select(EmailMessage.gmail_id).where(EmailMessage.gmail_id.in_(ids))))
        by: dict[str, int] = {}
        stored = linked = imported = changes = 0
        for mid in ids:
            if mid in known or mid in done:
                continue
            ctx.raise_if_stopping()
            raw, meta = gm.raw_message(mid)
            p = G.parse_message(raw)
            cls = classify(p["subject"], p["body"], p["from_addr"], senders)
            by[cls] = by.get(cls, 0) + 1
            with session_scope() as s:
                app_id, comp_id = link(s, p["from_addr"], p["subject"], p["body"], meta.get("threadId"))
                m = EmailMessage(gmail_id=mid, thread_id=meta.get("threadId"), direction="in", from_addr=p["from_addr"],
                                 to_addr=p["to"], subject=p["subject"], snippet=(meta.get("snippet") or "")[:500],
                                 body_text=p["body"][:20000], sent_at=p["sent_at"], classification=cls,
                                 application_id=app_id, company_id=comp_id, handled=cls in ("job_alert", "other"))
                s.add(m)
                s.flush()
                stored += 1
                if cls == "job_alert":
                    try:
                        r = import_alert_bytes(s, raw, _score_inline)
                        imported += r["new"]
                    except NoListings:
                        pass
                if app_id:
                    linked += 1
                    if apply_effect(s, s.get(Application, app_id), cls, m):
                        changes += 1
            if app_id and cls in ("interview", "documents_request", "rejection"):  # after the write transaction
                notify({"interview": "Interview invitation", "documents_request": "Documents requested",
                        "rejection": "Application rejected"}[cls], f"{p['from_addr']}: {p['subject'][:120]}",
                       kind="inbox", link="/inbox")
            done.add(mid)
            ctx.save_checkpoint(done=sorted(done))
        ctx.log(f"Gmail: {len(ids)} found, {stored} new, {linked} linked, {imported} vacancies imported", agent=self.name)
        return GmailOut(fetched=len(ids), stored=stored, by_class=by, linked=linked, jobs_imported=imported,
                        status_changes=changes)
