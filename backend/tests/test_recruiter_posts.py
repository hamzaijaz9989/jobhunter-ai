"""Recruiter post opportunities (brief §14): only the pasted text, never invented recipients."""
from app.services.recruiter_posts import analyse
from tests.test_applications import _wait, vp  # noqa: F401

POST = """🚀 We're hiring! Looking for a Business Development Representative to join our sales team at CloudNova Solutions.
Location: Lahore (Hybrid)
Requirements: 1-2 years B2B sales experience, HubSpot, excellent written and spoken English, CRM hygiene.
Interested candidates send your CV to careers@cloudnova.pk with the subject "BDR". #hiring #sales"""


def test_analyse_reports_only_what_the_post_says():
    a = analyse(POST)
    assert a["is_hiring"] and a["titles"] == ["Business Development Representative"]
    assert a["companies"][0] == {"name": "CloudNova Solutions", "from": "post text"}
    assert a["emails"] == ["careers@cloudnova.pk"] and a["locations"] == ["Lahore", "Hybrid"] and not a["missing"]
    g = analyse("Hiring: Senior React Developer\nCompany: Pixel Forge\nRemote. Please share your resume at hr.pixelforge@gmail.com")
    assert g["titles"] == ["Senior React Developer"] and g["companies"][0]["name"] == "Pixel Forge"
    assert any("free-mail" in w for w in g["warnings"])
    s = analyse("I am looking for a new job as SDR, any leads appreciated. #OpenToWork please share with your network")
    assert not s["is_hiring"] and not s["titles"] and any("job seeker" in w for w in s["warnings"])
    n = analyse("We're hiring a Marketing Executive at Brightline. DM me for details and the job description.")
    assert n["emails"] == [] and "how to apply (no e-mail address or link in the post)" in n["missing"]


def test_post_becomes_vacancy_with_the_address_from_the_post(client, vp, engine_stopped):  # noqa: F811
    bad = client.post("/api/recruiter-posts", json={"text": POST, "title": "Business Development Representative",
                                                    "company": "CloudNova Solutions", "recipient": "hr@cloudnova.pk"})
    assert bad.status_code == 400 and "not in the post" in bad.json()["detail"]
    seeker = client.post("/api/recruiter-posts", json={"text": "I am looking for a new job as SDR. #OpenToWork thanks all",
                                                       "title": "SDR", "company": "x"})
    assert seeker.status_code == 400
    r = client.post("/api/recruiter-posts", json={"text": POST, "post_url": "https://www.linkedin.com/posts/x-123",
                                                  "poster": "Ayesha R.", "title": "Business Development Representative",
                                                  "company": "CloudNova Solutions", "recipient": "careers@cloudnova.pk"})
    assert r.status_code == 200, r.text
    client.post("/api/system/start")
    t = _wait(client, r.json()["task_id"])
    client.post("/api/system/stop", json={"reason": "test"})
    assert t["status"] == "completed", t.get("error")
    out = t["result"]
    assert out["recipient"] == "careers@cloudnova.pk" and out["outcome"] == "new"
    job = client.get(f"/api/jobs/{out['job_id']}").json()
    assert job["source"] == "recruiter_post" and job["company"] == "CloudNova Solutions" and job["location"] == "Lahore, Hybrid"
    assert "Recruiter post by Ayesha R." in job["description"] and job["match_score"] is not None
    from app.db import session_scope
    from app.models import Job
    from app.services.applications import suggest
    with session_scope() as s:
        sg = suggest(s.get(Job, out["job_id"]))
    assert sg["method"] == "email" and sg["recipients"] == ["careers@cloudnova.pk"]


def test_phone_numbers_are_read_but_salaries_and_times_are_not():
    a = analyse("We're hiring a Sales Officer. Salary 50000-80000 PKR, timing 11:00 – 19:00. "
                "Apply now: call +92 300 1234567 or 042-35761234")
    assert a["phones"] == ["+92 300 1234567", "042-35761234"] and a["emails"] == []
    assert "how to apply (no e-mail address or link in the post)" not in a["missing"]
    assert any("phone or WhatsApp" in w for w in a["warnings"])
    assert analyse(POST)["phones"] == []
