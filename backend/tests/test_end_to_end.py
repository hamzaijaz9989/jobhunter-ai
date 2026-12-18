"""Phase 10 end-to-end: one vacancy through every phase, with Google mocked and no AI keys (deterministic paths).

verified profile -> vacancy + match score -> application (tailored resume, cover letter, Gmail draft)
-> approval -> sent once -> frozen record -> recruiter reply read from Gmail -> status + interview
preparation (automatic) -> reply draft (placeholder blocks approval) -> approved reply sent in thread
-> analytics -> backup -> STOP/START without reprocessing.
"""
import email
import email.policy
import itertools
import zipfile

import httpx
import pytest

from app.db import session_scope
from app.models import EmailMessage, InterviewPrep
from app.services import gmail as G
from tests.conftest import wait_for
from tests.test_applications import JD, GoogleMock, _wait, vp  # noqa: F401
from tests.test_replies import _connect

SEND = ("POST", "gmail.googleapis.com/gmail/v1/users/me/drafts/send")
INVITE = b"""From: Sara Khan <sara.khan@suedwind-logistik.de>
To: robin@example.test
Subject: Interview invitation - Backend Developer
Message-ID: <e2e-1@suedwind-logistik.de>
Date: Fri, 18 Dec 2026 09:00:00 +0100
Content-Type: text/plain; charset=utf-8

Dear Robin, thank you for your application. We would like to invite you to an interview for the Backend Developer role.
"""


class UniqueIdGoogle(GoogleMock):
    """Like the shared mock, but every sent message gets its own id (as real Gmail does)."""
    ids = itertools.count(1)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/drafts/send"):
            self.calls.append((req.method, f"{req.url.host}{req.url.path}"))
            return httpx.Response(200, json={"id": f"e2e-sent-{next(self.ids)}", "threadId": "e2e-t1", "labelIds": ["SENT"]})
        return super().__call__(req)


@pytest.fixture
def gmock(monkeypatch):
    m = UniqueIdGoogle()
    monkeypatch.setattr(G, "transport_override", httpx.MockTransport(m))
    yield m
    from app.core.secrets import secrets
    secrets().delete("google_oauth_token")


def test_whole_journey(client, vp, gmock, engine_stopped):  # noqa: F811
    _connect(client)
    client.post("/api/system/start")

    # Phase 4: vacancy, scored against the verified profile
    r = client.post("/api/jobs", json={"title": "Backend Developer", "company": "Suedwind Logistik GmbH",
                                       "description": JD + "\n\nPlease send your application to jobs@suedwind-logistik.de"})
    assert r.status_code == 200, r.text
    jid = r.json()["id"]
    job = client.get(f"/api/jobs/{jid}").json()
    assert job["match_score"] is not None and job["match_score"] > 0

    # Phase 3 + 6: application prepared with tailored documents and a Gmail draft (nothing sent)
    r = client.post("/api/applications", json={"job_id": jid, "method": "email", "confirm_different_position": True})
    aid = r.json()["id"]
    assert _wait(client, r.json()["task_id"])["status"] == "completed"
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "awaiting_approval" and a["recipient"] == "jobs@suedwind-logistik.de"
    assert {d["kind"] for d in a["documents"]} >= {"resume", "cover_letter"} and SEND not in gmock.calls

    # approval -> sent exactly once -> Phase 7 frozen record
    r = client.post(f"/api/applications/{aid}/approve", json={"confirm": True})
    _wait(client, r.json()["task_id"])
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "submitted" and gmock.calls.count(SEND) == 1
    assert a["archived_at"] and a["record"]["job"]["description"].startswith(JD[:40])
    assert {d["kind"] for d in a["archived_documents"]} >= {"resume", "cover_letter"}

    # Phase 8: the recruiter answers; JobHunter reads it, links it and moves the status
    gmock.inbox = {"e2e-in1": (INVITE, "e2e-t1")}
    t = _wait(client, client.post("/api/gmail/sync", json={"days": 7}).json()["task_id"])
    assert t["status"] == "completed", t.get("error")
    a = client.get(f"/api/applications/{aid}").json()
    assert a["status"] == "response_received", a["status"]

    # Phase 9: interview preparation started by itself, from the frozen record
    wait_for(lambda: client.get(f"/api/interviews/{aid}").json()["prep"] or None, timeout=60)
    prep = client.get(f"/api/interviews/{aid}").json()["prep"]
    assert prep["content"]["job"]["source"] == "frozen application record" and len(prep["content"]["questions"]) >= 5

    # Phase 8: reply draft -> placeholder blocks approval -> your edit -> approved -> sent in the thread
    with session_scope() as s:
        mid = s.query(EmailMessage).filter_by(gmail_id="e2e-in1").one().id
    d = client.post(f"/api/inbox/{mid}/reply", json={"use_ai": False}).json()
    assert d["to"] == "sara.khan@suedwind-logistik.de" and d["placeholders"]
    assert client.post(f"/api/replies/{d['id']}/approve").status_code == 400
    body = d["body"].replace(d["placeholders"][0], "Tuesday 10:00 or Thursday 14:00 PKT")
    for ph in d["placeholders"][1:]:
        body = body.replace(ph, "")
    assert client.put(f"/api/replies/{d['id']}", json={"body": body}).json()["placeholders"] == []
    r = client.post(f"/api/replies/{d['id']}/approve")
    assert _wait(client, r.json()["task_id"])["result"]["status"] == "sent"
    assert gmock.calls.count(SEND) == 2
    sent = email.message_from_bytes(gmock.drafts["d1"], policy=email.policy.default)
    assert sent["To"] == "sara.khan@suedwind-logistik.de" and sent["In-Reply-To"] == "<e2e-1@suedwind-logistik.de>"

    # Phase 9: analytics counts it as a submitted application with a response
    an = client.get("/api/analytics").json()
    assert an["totals"]["submitted"] >= 1 and an["totals"]["responses"] >= 1

    # Phase 10: backup holds the frozen files
    b = client.post("/api/system/backup").json()
    with zipfile.ZipFile(b["path"]) as z:
        assert any(n.startswith(f"applications/app-{aid}/") for n in z.namelist())

    # STOP / START: nothing is processed twice, nothing is sent again
    client.post("/api/system/stop", json={"reason": "e2e"})
    wait_for(lambda: client.get("/api/system/engine").json()["state"] == "stopped" or None)
    client.post("/api/system/start")
    t = _wait(client, client.post("/api/gmail/sync", json={"days": 7}).json()["task_id"])
    assert t["result"]["stored"] == 0 and gmock.calls.count(SEND) == 2
    with session_scope() as s:
        assert s.query(InterviewPrep).filter_by(application_id=aid).count() == 1
    assert client.get(f"/api/applications/{aid}").json()["status"] == "response_received"
    client.post("/api/system/stop", json={"reason": "e2e"})
