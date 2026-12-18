"""Phase 7 - Application CRM: frozen records, archived copies, search & filters, cross-marketplace duplicates."""
import io
import json
import uuid
import zipfile
from pathlib import Path

from app.config import get_settings
from app.db import session_scope
from app.models import Application, CoverLetter, Job, Resume
from tests.test_applications import vp  # noqa: F401  (fixture)

JD = ("We are hiring a Sales Development Representative to run outbound prospecting, qualify leads and book "
      "meetings for our account executives. Experience with HubSpot and cold calling is a plus.")


def _job(title="Sales Development Representative", company="Crmtest Labs", **kw) -> int:
    with session_scope() as s:
        j = Job(title=title, company=company, description=kw.pop("description", JD), source=kw.pop("source", "manual"),
                language="en", status="active", **kw)
        s.add(j)
        s.flush()
        return j.id


def _docs(job_id: int) -> tuple[int, int, Path]:
    d = get_settings().documents_dir / "crm-test" / uuid.uuid4().hex[:8]
    d.mkdir(parents=True, exist_ok=True)
    pdf, docx, cl = d / "cv.pdf", d / "cv.docx", d / "letter.pdf"
    pdf.write_bytes(b"%PDF-1.4 resume v1")
    docx.write_bytes(b"PK resume v1")
    cl.write_bytes(b"%PDF-1.4 letter v1")
    with session_scope() as s:
        r = Resume(job_id=job_id, template="modern", filename_base=f"cv-{uuid.uuid4().hex}", content={},
                   profile_hash="x", generation_method="deterministic", pdf_path=str(pdf), docx_path=str(docx))
        c = CoverLetter(job_id=job_id, filename_base=f"cl-{uuid.uuid4().hex}", content={}, text="Dear Hiring Team",
                        generation_method="deterministic", pdf_path=str(cl))
        s.add_all([r, c])
        s.flush()
        return r.id, c.id, pdf


def _apply(client, jid, **body) -> dict:
    r = client.post("/api/applications", json={"job_id": jid, "method": "marketplace_manual",
                                               "target_url": "https://www.linkedin.com/jobs/view/4099990001/", **body})
    return r


def test_submission_freezes_record_and_archives_exact_files(client, vp, engine_stopped):  # noqa: F811
    jid = _job(location="Lahore, Pakistan", remote="remote", url="https://www.linkedin.com/jobs/view/4099990001/")
    a = _apply(client, jid).json()
    rid, cid, pdf = _docs(jid)
    with session_scope() as s:
        app = s.get(Application, a["id"])
        app.resume_id, app.cover_letter_id, app.status = rid, cid, "manual_ready"
    r = client.post(f"/api/applications/{a['id']}/confirm-submitted", json={"note": "applied with LinkedIn Easy Apply"})
    assert r.status_code == 200, r.text
    d = client.get(f"/api/applications/{a['id']}").json()
    rec = d["record"]
    assert d["status"] == "submitted" and d["archived_at"] and rec["job"]["description"] == JD
    assert rec["job"]["location"] == "Lahore, Pakistan" and rec["application"]["marketplace"] == "linkedin"
    assert {x["kind"] for x in d["archived_documents"]} == {"resume", "cover_letter"} and len(d["archived_documents"]) == 3
    assert any(e["kind"] == "archived" for e in d["events"])

    # later changes never alter what was sent
    pdf.write_bytes(b"%PDF-1.4 resume v2 EDITED")
    with session_scope() as s:
        s.get(Job, jid).description = "changed later"
    d2 = client.get(f"/api/applications/{a['id']}").json()
    assert d2["record"]["job"]["description"] == JD
    got = client.get(f"/api/applications/{a['id']}/file/resume")
    assert got.status_code == 200 and got.content == b"%PDF-1.4 resume v1"
    arch = next(x for x in d2["archived_documents"] if x["name"] == "cv.docx")
    assert client.get(f"/api/applications/{a['id']}/archived/cv.docx").content == b"PK resume v1"
    assert client.get(f"/api/applications/{a['id']}/archived/..%2F..%2Fjobhunter.db").status_code == 404
    assert len(arch["sha256"]) == 64

    # export: everything in one ZIP
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/applications/{a['id']}/export").content))
    names = set(z.namelist())
    assert {"record.json", "history.json", "emails.json", "job-description.txt", "documents/cv.pdf"} <= names
    assert z.read("documents/cv.pdf") == b"%PDF-1.4 resume v1" and json.loads(z.read("record.json"))["job"]["id"] == jid

    # status tracking with an interview date
    r = client.post(f"/api/applications/{a['id']}/status", json={"status": "interview_scheduled",
                                                                  "when": "2027-01-05T15:30:00+05:00", "note": "call with HR"})
    assert r.status_code == 200 and r.json()["status"] == "interview_scheduled"
    assert client.get(f"/api/applications/{a['id']}").json()["interview_at"].startswith("2027-01-05T10:30")


def test_duplicate_across_marketplaces_needs_confirmation(client, vp, engine_stopped):  # noqa: F811
    j1 = _job(title="Business Development Executive", company="Dupecheck Pvt Ltd")
    j2 = _job(title="Business Development Executive (m/w/d)", company="Dupecheck", source="rozee")
    assert _apply(client, j1).status_code == 200
    r = _apply(client, j2)
    assert r.status_code == 409 and "possible duplicate" in r.json()["detail"]
    r = _apply(client, j2, confirm_different_position=True)
    assert r.status_code == 200
    assert any(e["kind"] == "duplicate_confirmed" for e in client.get(f"/api/applications/{r.json()['id']}").json()["events"])
    j3 = _job(title="Account Executive", company="Dupecheck")
    assert _apply(client, j3).status_code == 200  # different position at the same company is fine


def test_search_and_filters(client, vp, engine_stopped):  # noqa: F811
    ja = _job(title="Inside Sales Representative", company="Searchco Alpha", location="Karachi")
    jb = _job(title="Growth Associate", company="Searchco Beta", location="Remote",
              description=JD + " Our stack includes Clay and Apollo.")
    aa = _apply(client, ja).json()["id"]
    ab = client.post("/api/applications", json={"job_id": jb, "method": "manual",
                                                "target_url": "https://searchco-beta.example/careers/7"}).json()["id"]
    client.put(f"/api/applications/{aa}/notes", json={"notes": "Recruiter Sana called on Monday"})
    ids = lambda **p: {x["id"] for x in client.get("/api/applications", params=p).json()["items"]}  # noqa: E731
    assert ids(company="searchco alpha") == {aa}
    assert ids(title="growth") == {ab}
    assert ids(location="karachi") == {aa}
    assert ids(q="Apollo") == {ab}  # full-text over the vacancy description
    assert ids(q="sana") == {aa}  # your notes
    assert aa in ids(marketplace="linkedin") and ab not in ids(marketplace="linkedin")
    assert ab in ids(status="draft,preparing")
    body = client.get("/api/applications", params={"company": "searchco"}).json()
    assert body["total"] == 2 and set(body["pipeline"]) >= {"discovered", "shortlisted", "submitted", "offer"}
    assert ids(applied_from="2000-01-01T00:00:00", company="searchco") == set()  # neither submitted yet
