"""Uploads, extraction, grounding (anti-fabrication), conflicts, verification."""
import io

import docx

from app.db import session_scope
from app.models import ProfileIssue, ProfileItem
from app.services.documents import UploadRejected, validate_upload
from app.services.profile import fingerprint, ingest_items, is_grounded, norm
from tests.conftest import wait_for

RESUME = """Jane Example
jane.example@mail.test | +49 151 2345 6789 | linkedin.com/in/jane-example

Skills
Python, React, FastAPI, SQL, Docker

Languages
English: C1
German: B2

Experience
Software Engineer, Acme GmbH, Berlin (2021-03 to present)
"""


def _docx_bytes(text: str) -> bytes:
    d = docx.Document()
    for line in text.splitlines():
        d.add_paragraph(line)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_upload_validation_rules():
    for name, data in [("x.exe", b"MZ..."), ("x.pdf", b"not a pdf"), ("x.docx", b"PK\x03\x04garbage"),
                       ("x.txt", b"")]:
        try:
            validate_upload(name, data)
            raise AssertionError(f"{name} accepted")
        except UploadRejected:
            pass
    assert validate_upload("cv.txt", b"hello") == ".txt"
    assert validate_upload("cv.docx", _docx_bytes("hi")) == ".docx"


def test_grounding_blocks_fabrication():
    src = "Software Engineer at Acme GmbH 2021-2024. Python, React."
    assert is_grounded("Software Engineer at Acme GmbH", src)
    assert not is_grounded("Senior Director at Google", src)
    assert not is_grounded("", src)
    assert norm("ACME GmbH.") == norm("Acme")


def test_ingest_drops_ungrounded_and_flags_conflicts(client):
    src = "Acme GmbH - Software Engineer - 2021-03 to 2023-01. Acme GmbH Software Engineer 2020-01 start."
    with session_scope() as s:
        stats = ingest_items(s, [
            {"category": "experience", "data": {"employer": "Acme GmbH", "title": "Software Engineer", "start": "2021-03"},
             "source_quote": "Acme GmbH - Software Engineer - 2021-03"},
            {"category": "experience", "data": {"employer": "ACME", "title": "software engineer", "start": "2020-01"},
             "source_quote": "Acme GmbH Software Engineer 2020-01"},
            {"category": "certification", "data": {"name": "AWS Solutions Architect"},
             "source_quote": "AWS Certified Solutions Architect"},  # NOT in source -> dropped
            {"category": "experience", "data": {"employer": "Acme GmbH", "title": "Software Engineer", "start": "2021-03"},
             "source_quote": "Acme GmbH - Software Engineer"},  # exact duplicate
        ], src, None)
        assert stats["added"] == 1 and stats["conflicts"] == 1 and stats["ungrounded_dropped"] == 1
        assert stats["duplicates"] == 1
        issue = s.query(ProfileIssue).filter_by(kind="conflict").first()
        assert "start" in issue.message and len(issue.item_ids) == 2
    assert fingerprint("experience", {"employer": "Acme GmbH", "title": "SWE"}) == \
        fingerprint("experience", {"employer": "acme", "title": "swe"})


def test_upload_extract_verify_flow(client, engine_stopped):
    files = {"file": ("jane_cv.docx", _docx_bytes(RESUME),
                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
    r = client.post("/api/profile/documents?kind=resume", files=files).json()
    assert not r["duplicate"] and r["task_id"]
    # same bytes again -> duplicate, no second analysis
    r2 = client.post("/api/profile/documents?kind=resume", files=files).json()
    assert r2["duplicate"]

    client.post("/api/system/start")
    task = wait_for(lambda: next((t for t in client.get("/api/tasks").json()
                                  if t["id"] == r["task_id"] and t["status"] in ("completed", "failed")), None))
    assert task["status"] == "completed", task
    assert task["result"]["method"] == "heuristic"  # no LLM configured in tests -> honest fallback
    assert any("heuristics" in w for w in task["result"]["warnings"])

    items = client.get("/api/profile/items").json()
    names = {i["data"].get("name") for i in items if i["category"] == "skill"}
    assert {"Python", "React", "FastAPI"} <= names
    assert any(i["data"].get("field") == "email" for i in items)
    assert all(i["status"] == "proposed" for i in items)

    # nothing is usable for documents until verified
    assert client.get("/api/profile/master").json()["skill"] == []
    py = next(i for i in items if i["data"].get("name") == "Python")
    client.patch(f"/api/profile/items/{py['id']}", json={"status": "verified"})
    master = client.get("/api/profile/master").json()
    assert [x["name"] for x in master["skill"]] == ["Python"]

    # user-added fact is verified immediately and audited
    client.post("/api/profile/items", json={"category": "personal", "data": {"field": "name", "value": "Jane Example"}})
    issues = client.get("/api/profile/issues").json()
    assert not any("name" in x["message"] and x["kind"] == "missing" and "Personal" in x["message"] for x in issues)
    audit = client.get("/api/audit").json()
    assert any(a["action"] == "profile.item.add" for a in audit)


def test_conflict_resolution_keeps_chosen_version(client):
    with session_scope() as s:
        a = ProfileItem(category="language", data={"name": "German", "proficiency": "B1"}, fingerprint="t1")
        b = ProfileItem(category="language", data={"name": "German", "proficiency": "B2"}, fingerprint="t1")
        s.add_all([a, b])
        s.flush()
        iss = ProfileIssue(kind="conflict", message="German level differs", item_ids=[a.id, b.id])
        s.add(iss)
        s.flush()
        ids = (a.id, b.id, iss.id)
    assert client.patch(f"/api/profile/issues/{ids[2]}", json={"status": "resolved", "keep_item_id": ids[1]}).status_code == 200
    with session_scope() as s:
        assert s.get(ProfileItem, ids[1]).status == "verified"
        assert s.get(ProfileItem, ids[0]).status == "superseded"


CV_LAYOUT = """JORDAN EXAMPLE
Business Developer
jordan.example@example.org • +92 300 0000000 • linkedin.com/in/jordan-example

EXPERIENCE
Business Development Executive — Acme Commerce Jun 2026 – Present
B2B SaaS platform • Remote / Poland
• Drive B2B SaaS business development across international markets through
targeted prospecting and LinkedIn outreach.
• Lead discovery calls and live product demonstrations.
Junior Web Developer — Pixel Studio Sep 2023 – Oct 2024
• Built responsive websites for clients.

EDUCATION
Bachelor of Science in Software Engineering Oct 2019 – Nov 2023
Example University, Lahore • CGPA: 3.15 / 4.00

CORE SKILLS
Sales & BD: Business Development, Lead Generation, Objection
Handling, CRM & Pipeline Management
TOOLS & TECHNICAL SKILLS
Sales Tools: HubSpot, Apollo.io
"""


def test_heuristic_reads_common_cv_layout():
    """No AI key: roles become one structured entry each (title, employer, dates, bullets), not one line each."""
    from app.services.profile import heuristic_extract, is_grounded

    items = heuristic_extract(CV_LAYOUT)
    exp = [i["data"] for i in items if i["category"] == "experience"]
    assert len(exp) == 2 and not any(e.get("needs_structuring") for e in exp)
    a = exp[0]
    assert (a["title"], a["employer"], a["start"], a["end"]) == ("Business Development Executive", "Acme Commerce", "2026-06", None)
    assert a["location"] == "Remote / Poland" and len(a["responsibilities"]) == 2
    assert a["responsibilities"][0].endswith("targeted prospecting and LinkedIn outreach.")  # wrapped line joined
    edu = [i["data"] for i in items if i["category"] == "education"]
    assert edu == [{"degree": "Bachelor of Science in Software Engineering", "start": "2019-10", "end": "2023-11",
                    "institution": "Example University, Lahore", "grade": "3.15 / 4.00"}]
    skills = {i["data"]["name"]: i["data"]["kind"] for i in items if i["category"] == "skill"}
    assert skills["Objection Handling"] == "domain" and skills["HubSpot"] == "tool"
    assert not any(i["category"] == "education" and "SKILLS" in str(i["data"]) for i in items)
    name = next(i for i in items if i["category"] == "personal" and i["data"]["field"] == "name")
    assert name["data"]["value"] == "Jordan Example"
    assert all(is_grounded(i["source_quote"], CV_LAYOUT) for i in items)  # every item still quotes the CV


def test_mojibake_from_pdf_is_repaired():
    from app.services.documents import fix_mojibake

    bad = "Business Developer \u00e2\u20ac\u201d Nymfi Jul 2025 \u00e2\u20ac\u201c Jun 2026\n\u00e2\u20ac\u00a2 Led calls"
    assert fix_mojibake(bad) == "Business Developer \u2014 Nymfi Jul 2025 \u2013 Jun 2026\n\u2022 Led calls"
    assert fix_mojibake("Müller – ok") == "Müller – ok"
