"""Phase 3: vacancy analysis, assembly from verified facts, QA anti-fabrication, rendering, ATS, library."""
import json
from pathlib import Path

import docx
import pytest
from pypdf import PdfReader

from app.db import session_scope
from app.models import ProfileItem, Resume
from app.services.jd_analysis import detect_language, heuristic_analysis
from app.services.profile import verified_profile
from app.services.resume_builder import assemble, years_of_experience
from app.services.resume_qa import fact_check
from tests.conftest import wait_for

JD = """Senior Python Developer (m/w/d)

About us
We build logistics software.

Your tasks
- Design and build REST APIs with FastAPI
- Work with the product team

Requirements
- 5+ years of experience with Python
- FastAPI, PostgreSQL and Docker
- Kubernetes experience

Nice to have
- React
- Terraform
"""

PROFILE = [
    ("personal", {"field": "name", "value": "Robin Tester"}),
    ("personal", {"field": "email", "value": "robin@example.test"}),
    ("personal", {"field": "phone", "value": "+49 151 1111 2222"}),
    ("experience", {"employer": "Acme Logistics GmbH", "title": "Backend Developer", "location": "Berlin",
                    "start": "2020-01", "end": None,
                    "responsibilities": ["Built REST APIs in Python and FastAPI for shipment tracking",
                                         "Maintained PostgreSQL databases"],
                    "achievements": ["Reduced API latency by 35% through query optimisation"],
                    "technologies": ["Python", "FastAPI", "PostgreSQL"]}),
    ("experience", {"employer": "Beta Soft", "title": "Junior Developer", "start": "2018-03", "end": "2019-12",
                    "responsibilities": ["Developed internal tools in Python"]}),
    ("education", {"institution": "TU Example", "degree": "BSc Computer Science", "end": "2018"}),
    ("skill", {"name": "Python", "kind": "technical"}),
    ("skill", {"name": "FastAPI", "kind": "technical"}),
    ("skill", {"name": "PostgreSQL", "kind": "technical"}),
    ("skill", {"name": "Docker", "kind": "tools"}),
    ("skill", {"name": "React", "kind": "technical"}),
    ("language", {"name": "German", "proficiency": "B2"}),
]


@pytest.fixture(scope="module")
def profile(client):
    with session_scope() as s:
        s.query(ProfileItem).delete()
        for cat, data in PROFILE:
            s.add(ProfileItem(category=cat, data=data, status="verified", origin="user", confidence=1))
        # an UNVERIFIED fact that must never appear in a resume
        s.add(ProfileItem(category="skill", data={"name": "Kubernetes"}, status="proposed"))
        s.add(ProfileItem(category="certification", data={"name": "CKA Certified"}, status="rejected"))
    with session_scope() as s:
        return verified_profile(s)


def test_jd_analysis_heuristic():
    a = heuristic_analysis("Senior Python Developer", JD, [])
    assert {"Python", "FastAPI", "PostgreSQL", "Docker", "Kubernetes"} <= set(a["required_skills"])
    assert set(a["preferred_skills"]) >= {"React", "Terraform"}
    assert "React" not in a["required_skills"]
    assert a["seniority"] == "senior" and a["years_required"] == 5 and a["language"] == "en"
    assert detect_language("Wir suchen eine Entwicklerin für unser Team und die Plattform mit Python") == "de"


def test_years_of_experience_union():
    assert years_of_experience([{"start": "2018-01", "end": "2019-12"}, {"start": "2019-06", "end": "2020-12"}]) == 2
    assert years_of_experience([{"title": "no dates"}]) is None


def test_assemble_uses_only_verified(profile):
    a = heuristic_analysis("Senior Python Developer", JD, [])
    c = assemble(profile, a, "en")
    dump = json.dumps(c)
    assert "Kubernetes" not in dump and "CKA" not in dump
    assert c["header"]["name"] == "Robin Tester"
    assert [e["employer"] for e in c["experience"]] == ["Acme Logistics GmbH", "Beta Soft"]  # newest first
    tech = [s["name"] for s in c["skills"]["technical"]]
    assert tech[0] in ("Python", "FastAPI", "PostgreSQL")  # JD-relevant skills first


def test_fact_check_reverts_fabrications(profile):
    a = heuristic_analysis("Senior Python Developer", JD, [])
    c = assemble(profile, a, "en")
    acme = c["experience"][0]
    eid = acme["item_id"]
    acme["title"] = "Lead Architect"  # tampered structural fact
    acme["bullets"] = [
        {"text": "Designed FastAPI REST services in Python for shipment tracking", "source_ids": [eid], "tailored": True},
        {"text": "Cut API latency by 60% for 2 million users", "source_ids": [eid], "tailored": True},
        {"text": "Operated Kubernetes clusters in production", "source_ids": [eid], "tailored": True},
        {"text": "Worked closely with Google engineers", "source_ids": [eid], "tailored": True},
        {"text": "Maintained PostgreSQL databases", "source_ids": [99999], "tailored": True},
    ]
    c["summary"] = {"text": "Backend developer with 12 years of experience", "source_ids": [eid], "tailored": True}
    out, rep = fact_check(c, profile, a["keywords"])
    texts = [b["text"] for b in out["experience"][0]["bullets"]]
    assert "Designed FastAPI REST services in Python for shipment tracking" in texts  # supported rephrase kept
    joined = " ".join(texts)
    assert "60%" not in joined and "Kubernetes" not in joined and "Google" not in joined
    assert out["experience"][0]["title"] == "Backend Developer"
    assert out["summary"] is None  # "12 years" unsupported (computed is 6+)
    assert rep["tailored_sentences_reverted"] >= 4
    problems = " ".join(p for i in rep["issues"] for p in i["problems"])
    assert "numbers not in source" in problems and "Kubernetes" in problems and "Google" in problems
    assert "unknown/unverified" in problems and "title differs" in problems


def _wait_task(client, tid):
    return wait_for(lambda: next((t for t in client.get("/api/tasks?limit=200").json()
                                  if t["id"] == tid and t["status"] in ("completed", "failed")), None), timeout=30)


def test_generate_resume_end_to_end(client, profile, engine_stopped):
    job = client.post("/api/jobs", json={"title": "Senior Python Developer", "company": "Cargo AG",
                                         "description": JD, "location": "Berlin"}).json()
    r = client.post("/api/resumes/generate", json={"job_id": job["id"], "template": "modern"}).json()
    assert r["created"]
    client.post("/api/system/start")
    t = _wait_task(client, r["task_id"])
    assert t["status"] == "completed", t
    assert t["result"]["generation_method"] == "deterministic"  # no LLM configured in tests
    rid = t["result"]["resume_id"]

    res = client.get(f"/api/resumes/{rid}").json()
    assert res["job"]["company"] == "Cargo AG" and res["version"] == 1 and len(res["profile_hash"]) == 12
    with session_scope() as s:
        row = s.get(Resume, rid)
        pdf, dx = Path(row.pdf_path), Path(row.docx_path)
    assert pdf.exists() and dx.exists() and "Cargo-AG" in pdf.name and "_v1_" in pdf.name

    text = "\n".join(p.extract_text() for p in PdfReader(str(pdf)).pages)
    for needle in ("Robin Tester", "robin@example.test", "Professional Experience", "Education", "Skills",
                   "Acme Logistics GmbH", "Reduced API latency by 35%"):
        assert needle in text, needle
    assert "Kubernetes" not in text and "CKA" not in text
    d = docx.Document(str(dx))
    assert len(d.tables) == 0 and "Robin Tester" in d.paragraphs[0].text

    ats = res["ats_report"]
    assert 0 <= ats["score"] <= 100 and ats["pages"] >= 1
    cov = ats["coverage"]
    assert "Kubernetes" in cov["required_missing_gaps"]  # genuine gap, not added
    assert {"Python", "FastAPI", "PostgreSQL", "Docker"} <= set(cov["required_present"])

    # same profile + settings -> idempotent; forced -> new immutable version
    again = client.post("/api/resumes/generate", json={"job_id": job["id"], "template": "modern"}).json()
    assert not again["created"] and again["task_id"] == r["task_id"]
    v2 = client.post("/api/resumes/generate", json={"job_id": job["id"], "template": "classic", "language": "de"}).json()
    t2 = _wait_task(client, v2["task_id"])
    assert t2["status"] == "completed", t2
    res2 = client.get(f"/api/resumes/{t2['result']['resume_id']}").json()
    assert res2["version"] == 2 and res2["filename_base"] != res["filename_base"]
    pdf2 = client.get(f"/api/resumes/{res2['id']}/file?format=pdf")
    assert pdf2.status_code == 200 and pdf2.content.startswith(b"%PDF")
    assert "berufserfahrung" in "\n".join(p.extract_text() for p in PdfReader(__import__("io").BytesIO(pdf2.content)).pages).lower()
    assert client.get(f"/api/resumes/{rid}/file?format=docx").status_code == 200
    assert len(client.get(f"/api/resumes?job_id={job['id']}").json()) == 2


def test_ai_tailoring_with_lying_model_is_sanitised(client, profile, engine_stopped, monkeypatch):
    """Simulate an LLM that fabricates: QA must strip it before files are written."""
    import app.llm.router as router

    acme_id = next(e["id"] for e in profile["experience"] if e["employer"] == "Acme Logistics GmbH")

    def fake_complete(tier, system, prompt, **kw):
        if "tailoring a resume" not in system:
            raise router.LLMUnavailable("analysis via heuristics in this test")
        return router.LLMResult(json.dumps({
            "summary": {"text": "Backend developer building Python and FastAPI services for logistics.",
                        "source_ids": [acme_id]},
            "experience": [{"item_id": acme_id, "bullets": [
                {"text": "Built Python and FastAPI REST APIs for shipment tracking", "source_ids": [acme_id]},
                {"text": "Scaled Kubernetes platform serving 5 million requests daily", "source_ids": [acme_id]},
            ]}]}), "fake", "liar-1", 1)

    monkeypatch.setattr(router, "complete", fake_complete)
    job = client.post("/api/jobs", json={"title": "Python Engineer", "company": "Truth GmbH", "description": JD}).json()
    r = client.post("/api/resumes/generate", json={"job_id": job["id"], "template": "compact"}).json()
    client.post("/api/system/start")
    t = _wait_task(client, r["task_id"])
    assert t["status"] == "completed", t
    assert t["result"]["generation_method"] == "ai:fake:liar-1"
    assert t["result"]["tailored_sentences_reverted"] >= 1
    with session_scope() as s:
        row = s.get(Resume, t["result"]["resume_id"])
        text = "\n".join(p.extract_text() for p in PdfReader(row.pdf_path).pages)
    assert "Built Python and FastAPI REST APIs for shipment tracking" in text
    assert "Backend developer building Python and FastAPI services" in text
    assert "Kubernetes" not in text and "5 million" not in text


def test_qa_recheck_flags_facts_rejected_later(client, profile, engine_stopped):
    rid = client.get("/api/resumes").json()[-1]["id"]
    with session_scope() as s:  # user later rejects the Acme role
        acme = next(i for i in s.query(ProfileItem).filter_by(category="experience")
                    if i.data.get("employer") == "Acme Logistics GmbH")
        acme.status = "rejected"
    tid = client.post(f"/api/resumes/{rid}/recheck").json()["task_id"]
    client.post("/api/system/start")
    t = _wait_task(client, tid)
    assert t["status"] == "completed" and t["result"]["still_supported"] is False
    assert client.get(f"/api/resumes/{rid}").json()["qa_passed"] is False
    with session_scope() as s:
        acme = next(i for i in s.query(ProfileItem).filter_by(category="experience")
                    if i.data.get("employer") == "Acme Logistics GmbH")
        acme.status = "verified"


def test_generation_refuses_without_verified_profile(client, engine_stopped):
    with session_scope() as s:
        saved = [(i.id, i.status) for i in s.query(ProfileItem)]
        for i in s.query(ProfileItem):
            i.status = "proposed"
    try:
        r = client.post("/api/resumes/generate", json={"template": "modern", "force_new_version": True}).json()
        client.post("/api/system/start")
        t = _wait_task(client, r["task_id"])
        assert t["status"] == "failed" and "Verify facts" in t["error"]
    finally:
        with session_scope() as s:
            for iid, st in saved:
                s.get(ProfileItem, iid).status = st


def test_unstructured_facts_skipped_and_achievements_ranked_first():
    from app.services.resume_builder import structured_only

    vp = {c: [] for c in ("personal", "experience", "education", "skill", "certification", "language",
                          "project", "achievement", "preference")}
    vp["experience"] = [
        {"id": 1, "employer": "A", "title": "Dev", "start": "2021-01", "end": None,
         "responsibilities": ["Maintained internal tools"], "achievements": ["Cut costs by 20%"]},
        {"id": 2, "title": "Dev, A, Munich (2021 to present)", "needs_structuring": True},
    ]
    clean, skipped = structured_only(vp)
    assert [e["id"] for e in clean["experience"]] == [1] and len(skipped) == 1
    c = assemble(clean, None, "en")
    assert c["experience"][0]["bullets"][0]["text"] == "Cut costs by 20%"
