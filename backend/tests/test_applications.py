"""Phase 6 (+ Gmail): form planning, cover letters, approvals, real browser submission, Gmail, marketplaces."""
import email
import email.policy
import base64
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from app.db import session_scope
from app.models import Application, AuditLog, EmailMessage, Job, ProfileItem, SavedAnswer
from app.services import cover_letter as CL
from app.services import gmail as G
from app.services.form_fill import fingerprint, plan, readiness
from app.services.marketplaces import marketplace_for_url
from app.services.profile import verified_profile
from tests.conftest import wait_for

PROFILE = [
    ("personal", {"field": "name", "value": "Robin Tester"}),
    ("personal", {"field": "email", "value": "robin@example.test"}),
    ("personal", {"field": "phone", "value": "+49 151 1111 2222"}),
    ("personal", {"field": "location", "value": "Berlin"}),
    ("personal", {"field": "linkedin", "value": "https://www.linkedin.com/in/robin-tester"}),
    ("experience", {"employer": "Acme Logistics GmbH", "title": "Backend Developer", "start": "2020-01", "end": None,
                    "responsibilities": ["Built REST APIs in Python and FastAPI for shipment tracking"],
                    "achievements": ["Reduced API latency by 35% through query optimisation"],
                    "technologies": ["Python", "FastAPI", "PostgreSQL"]}),
    ("education", {"institution": "TU Example", "degree": "BSc Computer Science", "end": "2018"}),
    ("skill", {"name": "Python"}), ("skill", {"name": "FastAPI"}), ("skill", {"name": "PostgreSQL"}),
]
JD = ("Backend Developer (m/w/d)\n\nWe build logistics software in Berlin.\n\nRequirements\n- Python and FastAPI\n"
      "- PostgreSQL\n- Kubernetes\n\nWe look forward to your application.")


@pytest.fixture(scope="module")
def vp(client):
    with session_scope() as s:
        old = [(i.category, i.data, i.status) for i in s.query(ProfileItem)]
        s.query(ProfileItem).delete()
        for cat, data in PROFILE:
            s.add(ProfileItem(category=cat, data=data, status="verified", origin="user", confidence=1))
        s.add(ProfileItem(category="skill", data={"name": "Kubernetes"}, status="proposed"))
    with session_scope() as s:
        yield verified_profile(s)
    with session_scope() as s:
        s.query(ProfileItem).delete()
        for cat, data, st in old:
            s.add(ProfileItem(category=cat, data=data, status=st, origin="user", confidence=1))


def _wait(client, tid, timeout=120):
    return wait_for(lambda: next((t for t in client.get("/api/tasks?limit=300").json()
                                  if t["id"] == tid and t["status"] in ("completed", "failed")), None), timeout=timeout)


def _job(**kw) -> int:
    with session_scope() as s:
        j = Job(title=kw.pop("title", "Backend Developer"), company=kw.pop("company", "Nordwind Logistik GmbH"),
                description=kw.pop("description", JD), source="manual", language="en", status="active", **kw)
        s.add(j)
        s.flush()
        return j.id


# ---------------------------------------------------------------- pure planning
FIELDS = [
    {"jid": "jh-0", "kind": "text", "label": "First name *", "name": "first_name", "required": True},
    {"jid": "jh-1", "kind": "text", "label": "Last name *", "name": "last_name", "required": True},
    {"jid": "jh-2", "kind": "email", "label": "E-Mail-Adresse", "name": "mail", "required": True},
    {"jid": "jh-3", "kind": "tel", "label": "Telefon", "name": "tel", "required": False},
    {"jid": "jh-4", "kind": "text", "label": "Company name", "name": "company", "required": False},
    {"jid": "jh-5", "kind": "text", "label": "Wohnort", "name": "ort", "required": False},
    {"jid": "jh-6", "kind": "file", "label": "Lebenslauf (PDF)", "name": "cv", "required": True},
    {"jid": "jh-7", "kind": "textarea", "label": "Anschreiben", "name": "msg", "required": False},
    {"jid": "jh-8", "kind": "text", "label": "Gehaltsvorstellung *", "name": "salary", "required": True},
    {"jid": "jh-9", "kind": "radio", "label": "Do you need a work permit?", "name": "permit", "required": True,
     "options": [{"value": "y", "text": "Yes"}, {"value": "n", "text": "No"}]},
    {"jid": "jh-10", "kind": "checkbox", "label": "Ich habe die Datenschutzerklärung gelesen und stimme zu *",
     "name": "dsgvo", "required": True},
    {"jid": "jh-11", "kind": "checkbox", "label": "Talent pool: keep me informed", "name": "pool", "required": False},
    {"jid": "jh-12", "kind": "text", "label": "LinkedIn profile", "name": "li", "required": False},
]


def test_form_plan_uses_only_verified_facts_and_your_answers(vp):
    answers = [{"id": 7, "keywords": ["work permit", "arbeitserlaubnis"], "answer": "No"}]
    p = {f["jid"]: f for f in plan(FIELDS, vp, answers, resume={"id": 3, "path": "C:/x/cv.pdf"},
                                   cover={"id": 4, "text": "Dear Hiring Team...", "path": "C:/x/cl.pdf"})}
    assert (p["jh-0"]["value"], p["jh-1"]["value"]) == ("Robin", "Tester")
    assert p["jh-2"]["value"] == "robin@example.test" and p["jh-2"]["source"].startswith("profile:")
    assert p["jh-3"]["value"] == "+49 151 1111 2222" and p["jh-5"]["value"] == "Berlin"
    assert p["jh-4"]["value"] is None  # "Company name" is never filled with your name
    assert p["jh-6"]["source"] == "resume:3" and p["jh-7"]["source"] == "cover_letter:4"
    assert p["jh-8"]["status"] == "needs_user" and p["jh-8"]["value"] is None  # salary is never guessed
    assert p["jh-9"]["value"] == "n" and p["jh-9"]["source"] == "saved_answer:7"
    assert p["jh-10"]["status"] == "declaration" and p["jh-10"]["value"] is False  # consent never auto-ticked
    assert p["jh-11"]["status"] == "optional" and p["jh-11"]["value"] is None
    assert p["jh-12"]["value"].endswith("robin-tester")
    probs = readiness(list(p.values()))
    assert len(probs) == 2 and any("Gehalt" in x for x in probs) and any("Datenschutz" in x for x in probs)
    # your answers survive a re-read of the same form
    p["jh-8"].update(value="60.000 EUR", source="user", status="filled")
    p["jh-10"].update(value=True, user_confirmed=True, source="user")
    again = {f["jid"]: f for f in plan(FIELDS, vp, answers, resume=None, cover=None, previous=list(p.values()))}
    assert again["jh-8"]["value"] == "60.000 EUR" and again["jh-10"]["user_confirmed"] is True
    assert readiness([f for f in again.values() if f["jid"] != "jh-6"]) == []
    assert fingerprint(FIELDS) != fingerprint(FIELDS[:-1])


def test_cover_letter_is_fact_checked(vp):
    job = {"title": "Backend Developer", "company": "Nordwind Logistik GmbH"}
    det = CL.deterministic(vp, job, {"required_skills": ["Python", "Kubernetes"], "nice_to_have": []}, "en")
    clean, rep = CL.qa(det, vp, job)
    text = json.dumps(clean)
    assert rep["sentences_removed"] == 0 and "Kubernetes" not in text and "Acme Logistics GmbH" in text
    exp_id = next(i["id"] for i in vp["experience"])
    fake = {"paragraphs": [[
        {"text": "I am excited to apply for the Backend Developer role at Nordwind Logistik GmbH.", "source_ids": []},
        {"text": "At Acme Logistics GmbH I led a team of 12 engineers.", "source_ids": [exp_id]},
        {"text": "I also bring deep Kubernetes expertise.", "source_ids": []},
        {"text": "I reduced API latency by 35% through query optimisation.", "source_ids": [exp_id]}]]}
    clean, rep = CL.qa(fake, vp, job)
    kept = [s["text"] for p in clean["paragraphs"] for s in p]
    assert rep["sentences_removed"] == 2
    assert not any("12 engineers" in k or "Kubernetes" in k for k in kept) and any("35%" in k for k in kept)
    final = CL.finalize(clean, vp, job, "de")
    assert CL.plain_text(final).startswith("Sehr geehrte Damen und Herren,") and final["name"] == "Robin Tester"


# ---------------------------------------------------------------- marketplaces
JOBWARE_ALERT = b"""<html><body><a href="https://www.jobware.de/job/backend-developer-berlin-7654321.html?ref=mail">
Backend Developer</a><p>Hafen Software GmbH - Hamburg</p></body></html>"""


def test_custom_marketplace_and_no_marketplace_automation(client):
    mk = {m["key"]: m for m in client.get("/api/marketplaces").json()}
    assert {"linkedin", "indeed", "rozee", "mustakbil", "bayt", "wellfound", "stepstone", "xing"} <= set(mk)
    assert all(mk[k]["batch"] == 1 for k in ("linkedin", "indeed", "rozee", "mustakbil", "bayt", "wellfound"))
    assert mk["stepstone"]["batch"] == mk["xing"]["batch"] == 2  # Germany: later
    assert mk["indeed"]["login_url"] == "https://pk.indeed.com/" and mk["indeed"]["label"] == "Indeed Pakistan"
    bad = client.post("/api/marketplaces", json={"key": "jobware", "label": "Jobware", "domains": ["jobware.de"],
                                                 "job_url_pattern": r"jobware\.de/job/.*-(\d+)\.html"})
    assert bad.status_code == 400 and "example" in bad.json()["detail"]
    r = client.post("/api/marketplaces", json={
        "key": "jobware", "label": "Jobware", "domains": ["jobware.de"], "alert_senders": ["jobware.de"],
        "job_url_pattern": r"jobware\.de/job/[a-z0-9-]+-(\d+)\.html",
        "example_url": "https://www.jobware.de/job/data-analyst-1234567.html"})
    assert r.status_code == 200, r.text
    assert marketplace_for_url("https://www.jobware.de/job/x-1.html") == "jobware"
    imp = client.post("/api/jobs/import-alert", files={"file": ("alert.html", JOBWARE_ALERT, "text/html")}).json()
    assert imp["marketplace"] == "jobware" and imp["new"] == 1
    jid = imp["jobs"][0]["id"]
    # a marketplace page is never automated
    r = client.post("/api/applications", json={"confirm_different_position": True, "job_id": jid, "method": "employer_form",
                                               "target_url": "https://www.linkedin.com/jobs/view/4012345678/"})
    assert r.status_code == 400 and "marketplace" in r.json()["detail"]
    assert client.get(f"/api/applications/suggest/{jid}").json()["method"] == "marketplace_manual"
    assert client.delete("/api/marketplaces/jobware").status_code == 409  # history kept
    assert client.delete("/api/marketplaces/linkedin").status_code == 400


# ---------------------------------------------------------------- real browser, local employer form
FORM = """<!doctype html><html><head><title>Apply</title></head><body><h1>Backend Developer</h1>
<form action="{action}" method="post" enctype="multipart/form-data">
<label for="fn">First name *</label><input id="fn" name="first_name" required>
<label for="ln">Last name *</label><input id="ln" name="last_name" required>
<label for="em">E-mail *</label><input id="em" type="email" name="email" required>
<label for="ph">Phone</label><input id="ph" type="tel" name="phone">
<label for="co">Current company</label><input id="co" name="current_company">
<label for="cv">Resume / CV *</label><input id="cv" type="file" name="cv" required>
<label for="cl">Cover letter</label><textarea id="cl" name="cover"></textarea>
<label for="sal">Salary expectation *</label><input id="sal" name="salary" required>
<fieldset><legend>Do you need a work permit? *</legend>
<label><input type="radio" name="permit" value="yes" required> Yes</label>
<label><input type="radio" name="permit" value="no"> No</label></fieldset>
<label><input type="checkbox" name="privacy" required> I agree to the privacy policy *</label>
<label><input type="checkbox" name="newsletter"> Send me job news</label>
{extra}<button type="submit">Submit application</button></form></body></html>"""


class FormSite:
    def __init__(self):
        self.posts: list[dict] = []
        site = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, body: str):
                b = body.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                path = urlparse(self.path).path
                if path == "/form":
                    self._send(FORM.format(action="/submit", extra=""))
                elif path == "/form-captcha":
                    self._send(FORM.format(action="/submit", extra='<div class="g-recaptcha" data-sitekey="x" '
                                                                 'style="width:300px;height:78px;background:#eee"></div>'))
                elif path == "/form-unclear":
                    self._send(FORM.format(action="/submit-unclear", extra=""))
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self):
                n = int(self.headers["Content-Length"])
                raw = self.rfile.read(n)
                msg = email.message_from_bytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw,
                                               policy=email.policy.default)
                data = {}
                for part in msg.iter_parts():
                    name = part.get_param("name", header="content-disposition")
                    data[name] = ({"filename": part.get_filename(), "size": len(part.get_payload(decode=True) or b"")}
                                  if part.get_filename() else part.get_content().strip())
                site.posts.append({"path": self.path, "data": data})
                self._send("<h1>Thank you for your application!</h1><p>We will get back to you.</p>"
                           if self.path == "/submit" else "<h1>Page saved</h1>")

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


BROWSERS = {"chrome": [Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
                       Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe")],
            "msedge": [Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
                       Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe")]}
_channel = os.environ.get("JOBHUNTER_BROWSER_CHANNEL", "chrome")
needs_edge = pytest.mark.skipif(not any(p.exists() for p in BROWSERS.get(_channel, [])),
                                reason=f"{_channel} not installed")


@pytest.fixture
def form_site():
    s = FormSite()
    yield s
    s.close()


@needs_edge
def test_employer_form_prepared_approved_and_submitted_in_real_browser(client, vp, form_site, engine_stopped):
    with session_scope() as s:
        s.add(SavedAnswer(question="Work permit needed?", keywords=["work permit"], answer="No"))
    jid = _job(apply_url=form_site.base + "/form", url="https://nordwind-logistik.example/jobs/1")
    client.post("/api/system/start")
    r = client.post("/api/applications", json={"confirm_different_position": True, "job_id": jid})
    assert r.status_code == 200, r.text
    aid, tid = r.json()["id"], r.json()["task_id"]
    assert r.json()["method"] == "employer_form"
    t = _wait(client, tid)
    assert t["status"] == "completed", t["error"]
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "awaiting_approval" and a["screenshot"] and form_site.posts == []  # filled, NOT sent
    f = {x["label"]: x for x in a["fields"]}
    assert f["First name *"]["value"] == "Robin" and f["Current company"]["value"] is None
    assert f["Resume / CV *"]["source"].startswith("resume:") and f["Cover letter"]["source"].startswith("cover_letter:")
    assert f["Do you need a work permit? *"]["value"] == "no"
    assert len(a["problems"]) == 2  # salary + privacy declaration
    r = client.post(f"/api/applications/{aid}/approve", json={"confirm": True})
    assert r.status_code == 409 and len(r.json()["detail"]["problems"]) == 2
    r = client.patch(f"/api/applications/{aid}", json={"fields": [
        {"jid": f["Salary expectation *"]["jid"], "value": "60000"},
        {"jid": f["I agree to the privacy policy *"]["jid"], "confirmed": True}]})
    assert r.json()["problems"] == []
    r = client.post(f"/api/applications/{aid}/approve", json={"confirm": True, "note": "checked"})
    assert r.status_code == 200, r.text
    t = _wait(client, r.json()["task_id"])
    a = client.get(f"/api/applications/{aid}").json()
    assert t["status"] == "completed" and a["status"] == "submitted", (t, a["events"][:3])
    assert "Thank you for your application" in a["submission_evidence"]["text"] and a["result_screenshot"]
    assert len(form_site.posts) == 1
    d = form_site.posts[0]["data"]
    assert (d["first_name"], d["last_name"], d["email"], d["salary"], d["permit"], d["privacy"]) == \
        ("Robin", "Tester", "robin@example.test", "60000", "no", "on")
    assert "newsletter" not in d and d["current_company"] == ""
    assert d["cv"]["filename"].endswith(".pdf") and d["cv"]["size"] > 1000 and "Acme Logistics" in d["cover"]
    assert [x["kind"] for x in a["submitted_documents"]] == ["resume", "cover_letter"]
    with session_scope() as s:
        acts = {x.action for x in s.query(AuditLog).filter(AuditLog.target == f"application:{aid}")}
    assert {"application.create", "application.approved", "application.submit_started", "application.submit_result"} <= acts
    # nothing can be changed or sent twice after submission
    assert client.patch(f"/api/applications/{aid}", json={"email_subject": "x"}).status_code == 409
    assert client.post(f"/api/applications/{aid}/approve", json={"confirm": True}).status_code == 409


def _prepared(client, url):
    jid = _job(apply_url=url, title="Data Engineer")
    a = client.post("/api/applications", json={"confirm_different_position": True, "job_id": jid}).json()
    _wait(client, a["task_id"])
    d = client.get(f"/api/applications/{a['id']}").json()
    f = {x["label"]: x for x in d["fields"]}
    client.patch(f"/api/applications/{a['id']}", json={"fields": [
        {"jid": f["Salary expectation *"]["jid"], "value": "55000"},
        {"jid": f["Do you need a work permit? *"]["jid"], "value": "no"},
        {"jid": f["I agree to the privacy policy *"]["jid"], "confirmed": True}]})
    return a["id"]


@needs_edge
def test_captcha_is_handed_over_and_unconfirmed_result_is_not_submitted(client, vp, form_site, engine_stopped):
    client.post("/api/system/start")
    aid = _prepared(client, form_site.base + "/form-captcha")
    r = client.post(f"/api/applications/{aid}/approve", json={"confirm": True})
    assert r.status_code == 200, r.text
    _wait(client, r.json()["task_id"])
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "needs_you" and "CAPTCHA" in a["needs_you_reason"] and form_site.posts == []
    # you finished it yourself -> recorded with your note
    r = client.post(f"/api/applications/{aid}/confirm-submitted", json={"note": "solved captcha and sent"})
    assert r.json()["status"] == "submitted" and r.json()["submission_evidence"]["type"] == "user_confirmed"

    aid = _prepared(client, form_site.base + "/form-unclear")
    r = client.post(f"/api/applications/{aid}/approve", json={"confirm": True})
    _wait(client, r.json()["task_id"])
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "submission_unclear" and a["submitted_at"] is None and len(form_site.posts) == 1


@needs_edge
def test_closed_browser_window_is_reopened_and_crash_before_submit_is_safe(client, vp, form_site, engine_stopped, monkeypatch):
    from app.services import browser as B

    client.post("/api/system/start")
    aid = _prepared(client, form_site.base + "/form")
    b = B.browser()

    def close_like_user():  # you closed the JobHunter window: the old context object is dead
        ctx = b._ctx
        ctx.close()
        b._ctx = ctx
    b.call(close_like_user)
    r = client.post(f"/api/applications/{aid}/approve", json={"confirm": True})
    _wait(client, r.json()["task_id"])
    assert client.get(f"/api/applications/{aid}").json()["status"] == "submitted" and len(form_site.posts) == 1

    aid = _prepared(client, form_site.base + "/form")
    monkeypatch.setattr(B.BrowserService, "inspect_and_fill", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    r = client.post(f"/api/applications/{aid}/approve", json={"confirm": True})
    _wait(client, r.json()["task_id"])
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "needs_you" and "Nothing was sent" in a["needs_you_reason"] and a["approved_at"] is None
    assert len(form_site.posts) == 1


def test_submit_refuses_without_valid_approval(client, vp, engine_stopped):
    jid = _job(apply_url="https://careers.nordwind-logistik.example/apply/1")
    with session_scope() as s:
        a = Application(job_id=jid, method="employer_form", target_url="https://careers.nordwind-logistik.example/apply/1",
                        status="awaiting_approval", fields=[{"jid": "jh-0", "kind": "text", "label": "Name", "value": "Robin",
                                                             "status": "filled", "required": True}], documents=[])
        s.add(a)
        s.flush()
        aid = a.id
    from app.core.engine import Engine

    tid, _ = Engine.enqueue("application", {"application_id": aid, "action": "submit"}, idempotency_key="sub-noapp",
                            max_attempts=1)
    client.post("/api/system/start")
    t = _wait(client, tid)
    assert t["status"] == "failed" and "approval" in t["error"]
    # approved, then changed in the database behind the approval -> refused
    with session_scope() as s:
        a = s.get(Application, aid)
        a.status, a.approved_at, a.approval_snapshot = "approved", a.created_at, {"hash": "stale"}
    tid, _ = Engine.enqueue("application", {"application_id": aid, "action": "submit"}, idempotency_key="sub-stale",
                            max_attempts=1)
    t = _wait(client, tid)
    with session_scope() as s:
        st = s.get(Application, aid).status
    assert t["status"] == "failed" and "changed after you approved" in t["error"] and st == "awaiting_approval"


# ---------------------------------------------------------------- Gmail (mocked Google endpoints)
class GoogleMock:
    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.drafts: dict[str, bytes] = {}
        self.inbox: dict[str, tuple[bytes, str]] = {}

    def __call__(self, req: httpx.Request) -> httpx.Response:
        u = req.url
        self.calls.append((req.method, f"{u.host}{u.path}"))
        if u.host == "oauth2.googleapis.com" and u.path == "/token":
            form = parse_qs(req.content.decode())
            if form["grant_type"] == ["authorization_code"]:
                assert form["code"] == ["good-code"] and form["code_verifier"][0]
                return httpx.Response(200, json={"access_token": "at", "refresh_token": "rt", "expires_in": 3600,
                                                 "scope": " ".join(G.SCOPES)})
            return httpx.Response(200, json={"access_token": "at2", "expires_in": 3600})
        p = u.path.removeprefix("/gmail/v1/users/me")
        if p == "/profile":
            return httpx.Response(200, json={"emailAddress": "robin@example.test"})
        if p == "/drafts" and req.method == "POST":
            self.drafts["d1"] = base64.urlsafe_b64decode(json.loads(req.content)["message"]["raw"])
            return httpx.Response(200, json={"id": "d1"})
        if p == "/drafts/d1" and req.method == "PUT":
            self.drafts["d1"] = base64.urlsafe_b64decode(json.loads(req.content)["message"]["raw"])
            return httpx.Response(200, json={"id": "d1"})
        if p == "/drafts/send":
            return httpx.Response(200, json={"id": "m-sent", "threadId": "t1", "labelIds": ["SENT"]})
        if p == "/messages":
            return httpx.Response(200, json={"messages": [{"id": k} for k in self.inbox]})
        if p.startswith("/messages/"):
            raw, thread = self.inbox[p.split("/")[-1]]
            return httpx.Response(200, json={"id": p.split("/")[-1], "threadId": thread, "snippet": "…",
                                             "raw": base64.urlsafe_b64encode(raw).decode()})
        return httpx.Response(404, json={"error": "unexpected " + p})


CLIENT_JSON = json.dumps({"installed": {"client_id": "123-abc.apps.googleusercontent.com", "client_secret": "s3cr3t",
                                        "redirect_uris": ["http://127.0.0.1"]}})
INTERVIEW = """From: Anna Weber <anna.weber@nordwind-logistik.de>
To: robin@example.test
Subject: Einladung zum Vorstellungsgespräch - Backend Developer
Date: Fri, 18 Dec 2026 09:00:00 +0100
Content-Type: text/plain; charset=utf-8

Sehr geehrter Herr Tester, wir möchten Sie gerne zu einem Vorstellungsgespräch einladen. Passt Ihnen Dienstag?
""".encode()
ALERT = b"""From: LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>
To: robin@example.test
Subject: 1 new job for Backend Developer
Content-Type: text/html; charset=utf-8

<html><body><a href="https://www.linkedin.com/comm/jobs/view/4055555555/?trk=x">Platform Engineer</a>
<p>Gamma Cloud GmbH \xc2\xb7 Leipzig</p></body></html>"""


@pytest.fixture
def google(monkeypatch):
    m = GoogleMock()
    monkeypatch.setattr(G, "transport_override", httpx.MockTransport(m))
    yield m
    from app.core.secrets import secrets

    secrets().delete("google_oauth_token")


def test_gmail_connect_send_after_approval_and_inbox_sync(client, vp, google, engine_stopped):
    from app.core.security import PUBLIC_PATHS

    assert "/api/gmail/oauth/callback" in PUBLIC_PATHS  # Google's redirect carries no session cookie
    assert client.put("/api/gmail/client", json={"client_json": '{"web": {"client_id": "abc"}}'}).status_code == 400
    assert client.put("/api/gmail/client", json={"client_json": CLIENT_JSON}).status_code == 200
    url = client.post("/api/gmail/connect").json()["auth_url"]
    q = parse_qs(urlparse(url).query)
    assert q["redirect_uri"] == ["http://127.0.0.1:8765/api/gmail/oauth/callback"]
    assert set(q["scope"][0].split()) == set(G.SCOPES) and q["code_challenge_method"] == ["S256"]
    assert client.get("/api/gmail/oauth/callback", params={"state": "forged", "code": "good-code"}).status_code == 400
    ok = client.get("/api/gmail/oauth/callback", params={"state": q["state"][0], "code": "good-code"})
    assert ok.status_code == 200 and "Gmail connected" in ok.text
    assert client.get("/api/gmail/oauth/callback", params={"state": q["state"][0], "code": "good-code"}).status_code == 400
    st = client.get("/api/gmail/status").json()
    assert st["connected"] and st["email"] == "robin@example.test"

    jid = _job(title="Backend Developer", description=JD + "\n\nBitte senden Sie Ihre Bewerbung an karriere@nordwind-logistik.de")
    r = client.post("/api/applications", json={"confirm_different_position": True, "job_id": jid, "method": "email", "recipient": "boss@other.example"})
    assert r.status_code == 400 and "where you got it" in r.json()["detail"]
    client.post("/api/system/start")
    r = client.post("/api/applications", json={"confirm_different_position": True, "job_id": jid, "method": "email"})
    aid = r.json()["id"]
    _wait(client, r.json()["task_id"])
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "awaiting_approval" and a["recipient"] == "karriere@nordwind-logistik.de"
    assert a["recipient_source"] == "vacancy" and a["gmail_draft_id"] == "d1" and a["problems"] == []
    mime = email.message_from_bytes(google.drafts["d1"], policy=email.policy.default)
    assert mime["To"] == "karriere@nordwind-logistik.de" and mime["From"] == "robin@example.test"
    assert sorted(p.get_filename().split("_")[1] for p in mime.iter_attachments()) == ["CoverLetter", "Nordwind-Logistik-GmbH"]
    assert ("POST", "gmail.googleapis.com/gmail/v1/users/me/drafts/send") not in google.calls  # drafted, not sent
    # editing after approval voids it
    client.post("/api/system/stop", json={"reason": "test"})
    wait_for(lambda: client.get("/api/system/engine").json()["state"] == "stopped" or None)
    assert client.post(f"/api/applications/{aid}/approve", json={"confirm": True}).json()["status"] == "approved"
    r = client.patch(f"/api/applications/{aid}", json={"email_body": "Dear team, my application is attached.\n\nRobin Tester"})
    assert r.json()["status"] == "awaiting_approval" and r.json()["approved_at"] is None
    client.post("/api/system/start")
    t = _wait(client, max(x["id"] for x in client.get("/api/tasks?limit=50").json() if x["agent"] == "application"))
    assert t["status"] == "failed" and ("not approved" in t["error"] or "changed after" in t["error"])
    assert ("POST", "gmail.googleapis.com/gmail/v1/users/me/drafts/send") not in google.calls
    r = client.post(f"/api/applications/{aid}/approve", json={"confirm": True})
    _wait(client, r.json()["task_id"])
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "submitted" and a["submission_evidence"]["type"] == "gmail_sent"
    assert google.calls.count(("POST", "gmail.googleapis.com/gmail/v1/users/me/drafts/send")) == 1
    assert "my application is attached" in email.message_from_bytes(google.drafts["d1"], policy=email.policy.default) \
        .get_body(("plain",)).get_content()

    google.inbox = {"in1": (INTERVIEW, "t1"), "in2": (ALERT, "t9")}
    sends_before = len([c for c in google.calls if c[0] != "GET"])
    tid = client.post("/api/gmail/sync", json={"days": 7}).json()["task_id"]
    t = _wait(client, tid)
    assert t["status"] == "completed", t["error"]
    assert t["result"]["by_class"] == {"interview": 1, "job_alert": 1} and t["result"]["jobs_imported"] == 1
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "response_received" and any(e["classification"] == "interview" for e in a["emails"])
    assert len([c for c in google.calls if c[0] != "GET"]) == sends_before  # reading never writes
    inbox = client.get("/api/inbox").json()
    assert {i["classification"] for i in inbox["items"]} >= {"interview", "job_alert"}
    with session_scope() as s:
        assert s.query(EmailMessage).filter_by(gmail_id="in1").one().application_id == aid
    # a second sync stores nothing twice
    t = _wait(client, client.post("/api/gmail/sync", json={"days": 7}).json()["task_id"])
    assert t["result"]["stored"] == 0
    client.post("/api/gmail/disconnect")
    assert client.get("/api/gmail/status").json()["connected"] is False


def test_sign_in_and_self_apply_open_in_users_own_browser(client, monkeypatch):
    """Google refuses sign-in in an automated browser, so sign-ins go to the user's everyday Chrome."""
    import subprocess
    from app.services import browser as B

    opened: list[list[str]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: opened.append(args))
    monkeypatch.setattr(B, "browser", lambda: (_ for _ in ()).throw(AssertionError("automated window must not be used")))
    r = client.post("/api/marketplaces/linkedin/sign-in")
    assert r.status_code == 200, r.text
    assert opened and opened[-1][0].lower().endswith("chrome.exe") and opened[-1][1].startswith("https://")
    assert r.json()["opened_in"] == "chrome"
    mk = next(m for m in client.get("/api/marketplaces").json() if m["key"] == "linkedin")
    assert mk["can_check_cookie"] is False  # the user's own browser is never read
    with pytest.raises(ValueError):
        B.open_in_user_browser("file:///C:/Windows/system32/calc.exe")
