"""Reply drafts to recruiter e-mails: real recipient, fact-checked, placeholders block approval, send once."""
import email
import email.policy
import json
from urllib.parse import parse_qs, urlparse

from app.db import session_scope, utcnow
from app.llm.router import LLMResult
from app.models import Application, EmailMessage, Job, SavedAnswer
from app.services import applications as A
from tests.test_applications import CLIENT_JSON, JD, _wait, google, vp  # noqa: F401

RAW = b"""From: Anna Weber <anna.weber@nordwind-logistik.de>
To: robin@example.test
Subject: Interview invitation - Backend Developer
Message-ID: <abc123@nordwind-logistik.de>
Date: Fri, 18 Dec 2026 09:00:00 +0100
Content-Type: text/plain; charset=utf-8

Dear Robin, we would like to invite you to an interview. Which times are you available next week?
"""


def _connect(client):
    client.put("/api/gmail/client", json={"client_json": CLIENT_JSON})
    q = parse_qs(urlparse(client.post("/api/gmail/connect").json()["auth_url"]).query)
    assert client.get("/api/gmail/oauth/callback", params={"state": q["state"][0], "code": "good-code"}).status_code == 200


def _mail(sender="anna.weber@nordwind-logistik.de", gid="rep-in1") -> tuple[int, int]:
    with session_scope() as s:
        j = Job(title="Backend Developer", company="Nordwind Logistik GmbH", description=JD, source="manual",
                language="en", status="saved")
        s.add(j)
        s.flush()
        a = Application(job_id=j.id, method="email", status="manual_ready", fields=[], documents=[])
        s.add(a)
        s.flush()
        A.mark(s, a, "submitted", "test", "user")
        m = EmailMessage(gmail_id=gid, thread_id="t1", direction="in", from_addr=sender, to_addr="robin@example.test",
                         subject="Interview invitation - Backend Developer", sent_at=utcnow(), classification="interview",
                         body_text="Dear Robin, we would like to invite you to an interview. Which times are you available "
                                   "next week?", application_id=a.id)
        s.add(m)
        s.flush()
        return m.id, a.id


def test_reply_needs_your_input_approval_and_is_sent_once_in_thread(client, vp, google, engine_stopped):  # noqa: F811
    mid, aid = _mail()
    d = client.post(f"/api/inbox/{mid}/reply", json={"use_ai": False}).json()
    assert d["to"] == "anna.weber@nordwind-logistik.de" and d["subject"].startswith("Re: Interview invitation")
    assert d["placeholders"] and "availability" in d["qa_report"]["asked"]
    r = client.post(f"/api/replies/{d['id']}/approve")
    assert r.status_code == 400 and "placeholders" in r.json()["detail"]

    # your standard answer fills it; nothing about you is invented
    with session_scope() as s:
        s.add(SavedAnswer(question="Interview availability", keywords=["available"],
                          answer="Tuesday or Wednesday, 10:00-14:00 PKT"))
    d = client.post(f"/api/inbox/{mid}/reply", json={"use_ai": False}).json()
    assert "Tuesday or Wednesday, 10:00-14:00 PKT" in d["body"] and d["placeholders"] == []
    assert "Robin Tester" in d["body"]
    assert client.post(f"/api/replies/{d['id']}/approve").json()["detail"] == "Gmail is not connected"

    _connect(client)
    google.inbox = {"rep-in1": (RAW, "t1")}
    client.post("/api/system/start")
    ok = client.post(f"/api/replies/{d['id']}/approve").json()
    assert ok["approved"]
    t = _wait(client, ok["task_id"])
    assert t["status"] == "completed" and t["result"]["status"] == "sent", t.get("error")
    sends = [c for c in google.calls if c == ("POST", "gmail.googleapis.com/gmail/v1/users/me/drafts/send")]
    assert len(sends) == 1
    mime = email.message_from_bytes(google.drafts["d1"], policy=email.policy.default)
    assert mime["To"] == "anna.weber@nordwind-logistik.de" and mime["In-Reply-To"] == "<abc123@nordwind-logistik.de>"
    assert "Tuesday or Wednesday" in mime.get_body(("plain",)).get_content()
    with session_scope() as s:
        assert s.get(EmailMessage, mid).handled
        out = s.query(EmailMessage).filter_by(gmail_id="m-sent").one()
        assert out.classification == "reply" and out.direction == "out"
        assert out.to_addr == "anna.weber@nordwind-logistik.de" and out.application_id == aid
    assert client.put(f"/api/replies/{d['id']}", json={"body": "changed"}).status_code == 409
    assert client.post(f"/api/replies/{d['id']}/approve").status_code == 409
    client.post("/api/system/stop", json={"reason": "test"})


def test_edit_withdraws_approval_and_ai_draft_is_fact_checked(client, vp, monkeypatch, engine_stopped):  # noqa: F811
    mid, _ = _mail(gid="in-ai")
    with session_scope() as s:
        s.add(SavedAnswer(question="Interview availability", keywords=["available"], answer="Monday 11:00 PKT"))
    reply = json.dumps({"sentences": [
        {"text": "Thank you for the invitation.", "source_ids": []},
        {"text": "I built REST APIs in Python and FastAPI for shipment tracking.", "source_ids": [1]},
        {"text": "I led a team of 12 engineers at Google.", "source_ids": [1]},
        {"text": "I accept the offer and its terms.", "source_ids": []},
        {"text": "I am available on Monday 11:00 PKT.", "source_ids": ["answer:1"]}], "attach_resume": False})
    monkeypatch.setattr("app.llm.router.complete", lambda *a, **k: LLMResult(reply, "gemini", "m", 1))
    with session_scope() as s:
        from app.services.profile import verified_profile
        exp = verified_profile(s)["experience"][0]["id"]
        ans = s.query(SavedAnswer).filter_by(answer="Monday 11:00 PKT").one().id
    reply = reply.replace('"source_ids": [1]', f'"source_ids": [{exp}]').replace("answer:1", f"answer:{ans}")
    d = client.post(f"/api/inbox/{mid}/reply", json={"use_ai": True}).json()
    assert d["generation_method"] == "template" and d["qa_report"]["ai_pending"]  # plain draft at once
    client.post("/api/system/start")
    assert _wait(client, d["task_id"])["result"]["status"] == "drafted"
    client.post("/api/system/stop", json={"reason": "test"})
    d = client.get(f"/api/inbox/{mid}/replies").json()[0]
    assert d["generation_method"] == "ai:gemini:m"
    assert "shipment tracking" in d["body"] and "Monday 11:00 PKT" in d["body"]
    assert "Google" not in d["body"] and "accept" not in d["body"].lower()
    assert d["qa_report"]["sentences_removed"] == 2

    # approval is for exact text: an edit withdraws it
    with session_scope() as s:
        from app.models import ReplyDraft
        from app.services.replies import snapshot
        r = s.get(ReplyDraft, d["id"])
        r.status, r.approval_snapshot = "approved", snapshot(r)
    e = client.put(f"/api/replies/{d['id']}", json={"body": d["body"] + "\nP.S. thanks"}).json()
    assert e["status"] == "draft" and not e["approved"]


def test_no_reply_senders_are_refused(client, vp, engine_stopped):  # noqa: F811
    mid, _ = _mail(sender="noreply@jobs.example", gid="in-noreply")
    r = client.post(f"/api/inbox/{mid}/reply", json={"use_ai": False})
    assert r.status_code == 400 and "does not accept replies" in r.json()["detail"]
    with session_scope() as s:
        assert s.query(Application).count() >= 1


def test_your_edit_wins_over_a_pending_ai_rewrite(client, vp, monkeypatch, engine_stopped):  # noqa: F811
    mid, _ = _mail(gid="in-race")
    monkeypatch.setattr("app.llm.router.complete", lambda *a, **k: LLMResult(
        '{"sentences": [{"text": "Thank you for the invitation.", "source_ids": []}]}', "gemini", "m", 1))
    d = client.post(f"/api/inbox/{mid}/reply", json={"use_ai": True}).json()  # engine stopped: AI task waits
    mine = "Hello Anna,\n\nThank you - Monday at 11:00 PKT works for me.\n\nRobin Tester"
    assert client.put(f"/api/replies/{d['id']}", json={"body": mine}).json()["body"] == mine
    client.post("/api/system/start")
    assert _wait(client, d["task_id"])["result"]["status"] == "skipped"
    client.post("/api/system/stop", json={"reason": "test"})
    assert client.get(f"/api/inbox/{mid}/replies").json()[0]["body"] == mine
