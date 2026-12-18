"""Phase 9 - analytics & experiments, interview preparation + mock interview, career recommendations."""
from datetime import timedelta

from app.db import session_scope, utcnow
from app.llm.router import LLMResult
from app.models import Application, InterviewPrep, Job, MockAttempt, Setting
from app.services import analytics as AN
from app.services import applications as A
from app.services import career as C
from app.services import interview_prep as IP
from app.services.profile import verified_profile
from tests.test_applications import JD, _wait, vp  # noqa: F401


def _sent(company: str, title: str = "Backend Developer", statuses=(), tag=None, method="manual", days_ago=20,
          description=JD) -> int:
    with session_scope() as s:
        j = Job(title=title, company=company, description=description, source="manual", language="en", status="saved",
                match_score=75, posted_at=utcnow() - timedelta(days=days_ago + 2))
        s.add(j)
        s.flush()
        a = Application(job_id=j.id, method=method, status="manual_ready", fields=[], documents=[],
                        experiment_tag=tag, submitted_at=utcnow() - timedelta(days=days_ago))
        s.add(a)
        s.flush()
        A.mark(s, a, "submitted", "test", "user")
        for st in statuses:
            A.mark(s, a, st, "test", "user")
        return a.id


def test_analytics_counts_reached_stages_and_needs_enough_data(client, vp, engine_stopped):  # noqa: F811
    a1 = _sent("Analytico One", statuses=("interview_scheduled", "rejected"), tag="short letter")
    _sent("Analytico Two", tag="long letter")
    with session_scope() as s:
        assert {"interview_scheduled", "rejected"} <= AN.reached(s, s.get(Application, a1))
        r = AN.report(s)
    assert r["totals"]["submitted"] >= 2 and r["totals"]["interviews"] >= 1
    exp = next(e for e in r["experiments"] if e["dimension"] == "experiment")
    assert exp["verdict"] == "not_enough_data" and "5 submitted applications per variant" in exp["text"]
    assert any(x["days_since_applied"] >= 14 for x in r["follow_up"])  # 20 days without response

    for i in range(5):
        _sent(f"Expco A{i}", statuses=("response_received", "interview_scheduled"), tag="variant A")
        _sent(f"Expco B{i}", tag="variant B")
    r = client.get("/api/analytics").json()
    exp = next(e for e in r["experiments"] if e["dimension"] == "experiment")
    assert exp["verdict"] == "difference" and exp["best"] == "variant A" and "hint, not proof" in exp["text"]
    rows = {x["key"]: x for x in r["by"]["experiment"]}
    assert rows["variant A"]["interview_rate"] == 1.0 and rows["variant B"]["interview_rate"] == 0.0
    assert any("variant A" in s for s in r["suggestions"])
    assert r["by"]["industry"] and client.put(f"/api/applications/{a1}/experiment", json={"tag": "x"}).json()["experiment_tag"] == "x"


def test_interview_prep_only_after_response_and_answers_are_fact_checked(client, vp, engine_stopped, monkeypatch):  # noqa: F811
    aid = _sent("Prepco GmbH")
    assert client.post(f"/api/interviews/{aid}/prepare", json={}).status_code == 409  # waiting -> inactive
    assert client.get(f"/api/interviews/{aid}").json()["eligible"] is False

    # a response activates it automatically
    r = client.post(f"/api/applications/{aid}/status", json={"status": "response_received", "note": "recruiter replied"})
    assert r.status_code == 200
    tasks = [t for t in client.get("/api/tasks?limit=300").json() if t["agent"] == "interview_prep"
             and (t.get("payload") or {}).get("application_id") == aid]
    assert tasks and tasks[0]["status"] == "queued"
    client.post("/api/system/start")
    _wait(client, tasks[0]["id"])
    client.post("/api/system/stop", json={"reason": "test"})
    d = client.get(f"/api/interviews/{aid}").json()
    content = d["prep"]["content"]
    assert d["eligible"] and content["job"]["description"] == JD
    qs = {q["question"]: q for q in content["questions"]}
    py = next(q for t, q in qs.items() if "Python" in t)
    assert py["talking_points"] and all(isinstance(p["source_id"], int) for p in py["talking_points"])
    k8s = next(q for t, q in qs.items() if "Kubernetes" in t)
    assert not k8s["talking_points"] and "not in your verified profile" in k8s["note"]
    assert content["questions_to_ask"]

    # AI path: a fabricated sentence is removed, a supported one kept
    with session_scope() as s:
        exp_id = verified_profile(s)["experience"][0]["id"]
    reply = ('{"questions": [' + ",".join(
        '{"category": "role", "question": "Q%d about Python?", "why": "req", "answer": ['
        '{"text": "I built REST APIs in Python and FastAPI for shipment tracking.", "source_ids": [%d]},'
        '{"text": "I led a team of 12 engineers at Google.", "source_ids": [%d]}]}' % (i, exp_id, exp_id)
        for i in range(6)) + '], "questions_to_ask": [{"question": "How does the team use Kubernetes today?", "why": "x"},'
        '{"question": "How do you measure success in Salesforce?", "why": "x"}]}')
    monkeypatch.setattr("app.llm.router.complete", lambda *a, **k: LLMResult(reply, "gemini", "m", 1))
    with session_scope() as s:
        content, method, qa = IP.build(s, s.get(Application, aid), verified_profile(s))
    assert method == "ai:gemini:m" and qa["sentences_removed"] >= 6
    q1 = content["questions"][0]
    assert [x["text"] for x in q1["answer"]] == ["I built REST APIs in Python and FastAPI for shipment tracking."]
    asks = [x["question"] for x in content["questions_to_ask"]]
    assert "How does the team use Kubernetes today?" in asks and not any("Salesforce" in x for x in asks)


def test_mock_interview_feedback(client, vp, engine_stopped):  # noqa: F811
    aid = _sent("Mockco", statuses=("interview_scheduled",))
    with session_scope() as s:
        a = s.get(Application, aid)
        content, method, qa = IP.build(s, a, verified_profile(s), use_ai=False)
        s.add(InterviewPrep(application_id=aid, generation_method=method, content=content, qa_report=qa, created_at=utcnow()))
    q = next(x for x in content["questions"] if "Python" in x["question"])
    r = client.post(f"/api/interviews/{aid}/mock", json={"question_id": q["id"], "question": q["question"],
                                                          "answer": "um basically we used Kubernetes, you know, um", "ai": False})
    fb = r.json()["feedback"]
    text = " ".join(fb["improvements"])
    assert "Short answer" in text and "Kubernetes" in text and "Does not mention 'Python'" in text
    good = ("At Acme Logistics I built REST APIs in Python and FastAPI for shipment tracking. I was asked to speed up "
            "slow endpoints, so I profiled the queries and rewrote the slowest ones. As a result latency dropped by 35% "
            "and the operations team could track shipments in near real time, which reduced support tickets. I also "
            "documented the changes for the team.")
    fb2 = client.post(f"/api/interviews/{aid}/mock", json={"question": q["question"], "answer": good, "ai": False}).json()["feedback"]
    assert any("Mentions 'Python'" in x for x in fb2["strengths"]) and not any("verified profile" in x for x in fb2["improvements"])
    with session_scope() as s:
        assert s.query(MockAttempt).count() >= 2


def test_career_evidence_and_advice_cite_evidence(client, vp, engine_stopped, monkeypatch):  # noqa: F811
    desc = ("Requirements\n- Python\n- Kubernetes\n- Docker\n- AWS Certified Solutions Architect\n"
            "Fluent German required.\nNice to have\n- Terraform")
    with session_scope() as s:
        for i in range(4):
            s.add(Job(title=f"Platform Engineer {i}", company=f"Careerco {i}", description=desc, source="manual",
                      language="en", status="active", match_score=70))
    ev = client.get("/api/career").json()["evidence"]
    miss = {m["skill"]: m for m in ev["missing_skills"]}
    assert "Kubernetes" in miss and miss["Kubernetes"]["required_in"] >= 4 and miss["Kubernetes"]["examples"]
    assert "Python" not in miss and any(m["skill"] == "Python" for m in ev["matched_skills"])
    assert "German" not in miss  # languages are reported in their own section
    assert any("AWS Certified" in c["name"] for c in ev["certifications"])
    assert any(lang["language"] == "German" and not lang["in_profile"] for lang in ev["languages"])

    with session_scope() as s:
        vpx = verified_profile(s)
        e2 = C.evidence(s, vpx)
    reply = ('{"recommendations": [{"type": "project", "title": "Deploy your FastAPI service on Kubernetes", '
             '"why": "asked in many vacancies", "action": "build it", "evidence": ["skill:kubernetes"], "priority": "high"},'
             '{"type": "learning", "title": "Become a blockchain expert", "why": "trendy", "action": "x", "evidence": ["made:up"]}]}')
    monkeypatch.setattr("app.llm.router.complete", lambda *a, **k: LLMResult(reply, "gemini", "m", 1))
    recs, method, dropped = C.advice(e2, vpx)
    assert [r["title"] for r in recs] == ["Deploy your FastAPI service on Kubernetes"]
    assert dropped == ["Become a blockchain expert"] and method == "ai:gemini:m"
    # task path stores the advice
    tid = client.post("/api/career/advice", json={"days": 60}).json()["task_id"]
    client.post("/api/system/start")
    _wait(client, tid)
    client.post("/api/system/stop", json={"reason": "test"})
    with session_scope() as s:
        adv = s.get(Setting, "career_advice").value
    assert adv["recommendations"] and adv["jobs_analysed"] >= 4
