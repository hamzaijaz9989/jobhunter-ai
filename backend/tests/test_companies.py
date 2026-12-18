"""Phase 5: company research, legitimacy checks, vacancy risk, trust assessment and the application gate."""
from datetime import timedelta

import httpx
import pytest

import app.services.sources.base as srcbase
from app.db import session_scope, utcnow
from app.models import AuditLog, Company, Job, Task
from app.services.company_research import assess, parse_legal_notice, research_company
from app.services.vacancy_risk import registrable_domain, scan_vacancy
from tests.conftest import wait_for
from tests.test_discovery import JD_DE, JD_EN, Net, verified  # noqa: F401  (fixture)

GLEIF = "https://api.gleif.org/api/v1/lei-records"


@pytest.fixture
def net(monkeypatch):
    n = Net()
    monkeypatch.setattr(srcbase, "transport_override", httpx.MockTransport(n))
    return n


def _wait(client, tid, timeout=30):
    return wait_for(lambda: next((t for t in client.get("/api/tasks?limit=300").json()
                                  if t["id"] == tid and t["status"] in ("completed", "failed")), None), timeout=timeout)


def gleif_record(name, city, reg, status="ACTIVE", lei="5299000TESTLEI00001"):
    return {"type": "lei-records", "id": lei, "attributes": {
        "lei": lei, "entity": {"legalName": {"name": name}, "legalAddress": {"city": city, "country": "DE"},
                               "registeredAs": reg, "status": status, "legalForm": {"id": "2HBR"}},
        "registration": {"status": "ISSUED", "initialRegistrationDate": "2016-01-01T00:00:00Z"}}}


def site(net, host, name, reg="HRB 123456 B", vat="DE123456789", robots="", impressum_path="/impressum",
         homepage_extra=""):
    net.route(f"https://{host}/robots.txt", httpx.Response(200, text=robots))
    net.route(f"https://{host}", httpx.Response(200, headers={"content-type": "text/html"}, text=(
        f"<html><head><title>{name}</title><script src='https://www.google.com/recaptcha/api.js'></script></head>"
        f"<body><a href='{impressum_path}'>Impressum</a> <a href='https://www.linkedin.com/company/acme-logistics'>in</a>"
        f"{homepage_extra}</body></html>")))
    net.route(f"https://{host}{impressum_path}", httpx.Response(200, headers={"content-type": "text/html"}, text=(
        f"<html><body><h1>Impressum</h1><p>{name}<br>Musterstraße 1, 10115 Berlin</p>"
        f"<p>Registergericht: Amtsgericht Charlottenburg, {reg}</p><p>USt-IdNr.: {vat}</p></body></html>")))


# ---------------------------------------------------------------- vacancy text
def test_vacancy_scan_finds_fraud_signs_without_false_alarms():
    def codes(text, **kw):
        return {f["code"] for f in scan_vacancy("Job", text, kw.pop("company", "Acme GmbH"), **kw)}

    assert codes(JD_EN) == set() and codes(JD_DE) == set()
    assert "payment_request" in codes(JD_EN + "\nYou must pay a registration fee of 99 EUR before your first day.")
    assert "payment_request" in codes(JD_DE + "\nKeine Erfahrung nötig! Bitte zahlen Sie vorab die Bearbeitungsgebühr.")
    assert "payment_request" not in codes(JD_EN + "\nWe cover your training fees and certification costs.")
    assert "payment_request" not in codes(JD_DE + "\nKeine Vermittlungsgebühr für Bewerber. Wir übernehmen Schulungsgebühren.")
    assert "money_mule" in codes(JD_DE + "\nAls Finanzagent leiten Sie Zahlungen weiter.")
    assert "money_mule" in codes(JD_EN + "\nYou will receive payments into your account and transfer funds to our partners.")
    assert "early_sensitive_data" in codes(JD_DE + "\nBitte senden Sie uns vorab eine Personalausweiskopie.")
    assert "early_sensitive_data" in codes(JD_DE + "\nBitte senden Sie vorab eine Kopie Ihres Personalausweises.")
    assert "early_sensitive_data" not in codes(JD_DE + "\nBitte senden Sie uns Ihren Lebenslauf und Ihre Zeugnisse.")
    assert "early_sensitive_data" in codes(JD_EN + "\nPlease send a copy of your passport and bank details with your CV.")
    assert "cheque_scheme" in codes(JD_EN + "\nWe will mail you a cheque; deposit the cheque to buy your equipment.")
    assert "messenger_contact" in codes(JD_EN + "\nApply now via WhatsApp: +49 170 000000")
    f = scan_vacancy("Job", JD_EN + "\nSend your CV to acme.hr.jobs@gmail.com", "Acme GmbH")
    assert any(x["code"] == "freemail_contact" and "gmail.com" in x["evidence"] for x in f)
    assert "agency_posting" in codes(JD_DE + "\nIm Auftrag unseres Kunden suchen wir ...")
    # e-mail / apply link compared with the confirmed company domain
    assert codes(JD_EN + "\nMail jobs@acme.de", company_domain="acme.de") == set()
    assert "email_domain_mismatch" in codes(JD_EN + "\nMail jobs@acme-hr-team.com", company_domain="acme.de")
    assert "apply_domain_mismatch" in codes(JD_EN, apply_url="https://acme-careers.xyz/apply", company_domain="acme.de")
    assert codes(JD_EN, apply_url="https://boards.greenhouse.io/acme/jobs/1", company_domain="acme.de") == set()
    assert "anonymous_employer" in codes(JD_EN, company="(unknown company)")
    assert registrable_domain("https://jobs.eu.example.co.uk/x") == "example.co.uk"


def test_legal_notice_parsing():
    t = "Acme Logistics GmbH\nSitz: Berlin\nAmtsgericht Berlin-Charlottenburg HRB 98765 B\nUSt-IdNr.: DE 123456789"
    r = parse_legal_notice(t, "Acme Logistics")
    assert r["name_found"] and r["register_number"] == "HRB 98765 B" and r["vat_id"] == "DE123456789"
    assert r["register_court"].startswith("Berlin")
    assert not parse_legal_notice(t, "Totally Different AG")["name_found"]


def test_assessment_rules():
    ok_site = {"website_ok": True, "legal_named": True, "legal_ids": True, "https": True}
    assert assess({}, [], {})[0] == "needs_verification"
    assert assess(ok_site, [], {})[0] == "appears_legitimate"
    assert assess(ok_site | {"gleif_active": True, "gleif_by_register": True}, [], {})[0] == "verified"
    assert assess(ok_site, [], {"register_confirmed": True})[0] == "verified"      # your manual register check
    assert assess({"gleif_active": True}, [], {})[0] == "appears_legitimate"       # registered, no site found
    assert assess(ok_site | {"gleif_active": True}, [{"severity": "major", "title": "x"}], {})[0] == "suspicious"
    assert assess(ok_site, [], {"reported_scam": True})[0] == "high_risk"
    # a legal notice naming someone else is not identity
    assert assess({"website_ok": True, "legal_named": False, "legal_ids": True}, [], {})[0] == "needs_verification"


# ---------------------------------------------------------------- research against mocked public sources
def test_research_verifies_registered_company(net):
    site(net, "www.acme-logistics.com", "Acme Logistics GmbH")
    net.route(GLEIF, lambda req: {"data": [gleif_record("Acme Logistics GmbH", "Berlin", "HRB 123456 B")]
                                  if req.url.params.get("filter[entity.registeredAs]") == "HRB 123456 B" else []})
    net.route("https://rdap.org/domain/acme-logistics.com", {"events": [
        {"eventAction": "registration", "eventDate": "2011-03-01T00:00:00Z"}]})
    r = research_company("Acme Logistics GmbH", website=None, jobs=[
        {"title": "Dev", "url": "https://www.acme-logistics.com/careers/1", "apply_url": None, "description": JD_EN,
         "location": "Berlin", "sources": [{"key": "bundesagentur", "kind": "bundesagentur"}]}])
    lvl, why = assess(r.signals, r.flags, {})
    assert lvl == "verified", (why, r.evidence)
    assert r.facts["register_number"] == "HRB 123456 B" and r.facts["vat_id"] == "DE123456789"
    assert r.facts["lei"] == "5299000TESTLEI00001" and r.facts["domain"] == "acme-logistics.com"
    assert r.facts["linkedin_url"].endswith("/company/acme-logistics")
    assert not any("linkedin.com" in c for c in net.calls)                 # linked, never fetched
    assert not r.flags and all(e.get("detail") for e in r.evidence)
    checks = {e["check"]: e["result"] for e in r.evidence}
    assert checks["GLEIF legal-entity register"] == "positive" and checks["Domain age"] == "positive"
    assert checks["Wikidata"] == "unavailable"                              # needs a configured contact
    assert not any("wikidata.org" in c for c in net.calls)


def test_research_respects_robots_and_flags_risks(net):
    # robots.txt forbids us -> not fetched, reported as "could not check", not as a warning
    net.route("https://www.private-co.com/robots.txt", httpx.Response(200, text="User-agent: *\nDisallow: /"))
    net.route(GLEIF, {"data": []})
    r = research_company("Private Co GmbH", website="https://www.private-co.com", jobs=[])
    assert [c for c in net.calls if "private-co.com" in c] == ["https://www.private-co.com/robots.txt"]
    assert {e["check"]: e["result"] for e in r.evidence}["Website"] == "unavailable"
    assert not r.flags and assess(r.signals, r.flags, {})[0] == "needs_verification"

    # brand-new domain + inactive registered entity -> suspicious
    site(net, "www.fresh-corp.com", "Fresh Corp GmbH", reg="HRB 555")
    net.route(GLEIF, {"data": [gleif_record("Fresh Corp GmbH", "Hamburg", "HRB 555", status="INACTIVE")]})
    net.route("https://rdap.org/domain/fresh-corp.com", {"events": [
        {"eventAction": "registration", "eventDate": (utcnow() - timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%SZ")}]})
    r = research_company("Fresh Corp GmbH", website="www.fresh-corp.com", jobs=[])
    codes = {f["code"]: f["severity"] for f in r.flags}
    assert codes == {"young_domain": "major", "entity_inactive": "major"}
    assert assess(r.signals, r.flags, {})[0] == "suspicious"

    # an apply link on an unrelated domain is only accepted if its legal notice names the company
    site(net, "www.random-host.net", "Somebody Else Ltd")
    net.route(GLEIF, {"data": []})
    r = research_company("Nordwind Software GmbH", website=None, jobs=[
        {"title": "Dev", "url": "https://www.random-host.net/job/1", "apply_url": None, "description": "",
         "location": "Kiel", "sources": []}])
    assert "website" not in r.facts and assess(r.signals, r.flags, {})[0] == "needs_verification"


# ---------------------------------------------------------------- API, agent and gate
def test_company_research_end_to_end(client, net, engine_stopped):
    site(net, "www.acme-logistics.com", "Acme Logistics GmbH")
    net.route(GLEIF, lambda req: {"data": [gleif_record("Acme Logistics GmbH", "Berlin", "HRB 123456 B")]
                                  if "HRB" in (req.url.params.get("filter[entity.registeredAs]") or "") else []})
    net.route("https://rdap.org/domain/acme-logistics.com", {"events": [
        {"eventAction": "registration", "eventDate": "2011-03-01T00:00:00Z"}]})

    ok = client.post("/api/jobs", json={"title": "Backend Engineer", "company": "Acme Logistics GmbH", "location": "Berlin",
                                        "url": "https://www.acme-logistics.com/careers/42", "description": JD_EN}).json()
    assert ok["trust_level"] is None and ok["company_info"]["research_status"] == "pending"  # nothing alarming, not researched
    cid = ok["company_id"]
    # same employer written differently -> same company record
    other = client.post("/api/jobs", json={"title": "Data Engineer", "company": "ACME Logistics", "location": "Berlin",
                                           "description": JD_EN.replace("Backend", "Data")}).json()
    assert other["company_id"] == cid

    tid = client.post(f"/api/companies/{cid}/research").json()["task_id"]
    client.post("/api/system/start")
    t = _wait(client, tid)
    assert t["status"] == "completed" and t["result"]["researched"] == 1, t
    c = client.get(f"/api/companies/{cid}").json()
    assert c["trust_level"] == "verified" and c["register_number"] == "HRB 123456 B"
    assert "verified" in c["summary"] and "HRB 123456 B" in c["summary"]
    assert {l["label"].split(" ")[0] for l in c["manual_links"]} >= {"Handelsregister", "LinkedIn"}
    assert client.get(f"/api/jobs/{ok['id']}").json()["trust_level"] == "verified"
    assert any(i["id"] == cid for i in client.get("/api/companies?trust=verified").json()["items"])

    # your manual checks and overrides are audited; an override needs a reason
    assert client.patch(f"/api/companies/{cid}", json={"trust_override": "suspicious"}).status_code == 400
    c = client.patch(f"/api/companies/{cid}", json={"trust_override": "suspicious",
                                                    "override_note": "Recruiter asked for my ID by phone"}).json()
    assert c["trust_level"] == "suspicious" and c["computed_level"] == "verified"
    assert client.get(f"/api/jobs/{ok['id']}").json()["trust_level"] == "suspicious"
    c = client.patch(f"/api/companies/{cid}", json={"trust_override": "none", "manual_checks": {"linkedin": "found"}}).json()
    assert c["trust_level"] == "verified" and c["manual_checks"]["linkedin"] == "found"
    with session_scope() as s:
        assert s.query(AuditLog).filter(AuditLog.action == "company.update", AuditLog.target == f"company:{cid}").count() == 2
    client.post("/api/system/stop")


def test_high_risk_vacancy_needs_explicit_review(client, net, verified, engine_stopped):
    scam = JD_EN + "\nBefore you start you must pay a registration fee of 150 EUR. Contact us on WhatsApp."
    j = client.post("/api/jobs", json={"title": "Remote Package Assistant", "company": "Quick Money Logistics",
                                       "description": scam}).json()
    assert j["trust_level"] == "high_risk"                                  # immediately, before any research
    codes = [f["code"] for f in j["risk_flags"]]
    assert codes[0] == "payment_request" and "messenger_contact" in codes   # most severe first
    assert j["risk_gate"] == {"allowed": False, "requires_ack": True, "acknowledged_at": None,
                              "reasons": ["Asks you to pay"]}
    assert client.get("/api/jobs?recommended=true&q=Quick Money").json()["total"] == 0
    assert client.get("/api/jobs?trust=high_risk&q=Quick").json()["total"] == 1

    # documents for it are refused until you review the warning
    from app.core.engine import engine
    with session_scope() as s:
        assert s.get(Job, j["id"]).trust_level == "high_risk"
    tid, _ = engine.enqueue("resume_architect", {"job_id": j["id"], "template": "modern"}, idempotency_key="hr-res-1")
    client.post("/api/system/start")
    t = _wait(client, tid)
    assert t["status"] == "failed" and "HIGH RISK" in t["error"], t
    client.post("/api/system/stop")

    assert client.post(f"/api/jobs/{j['id']}/risk-ack", json={"note": "ok"}).status_code == 422
    g = client.post(f"/api/jobs/{j['id']}/risk-ack", json={"note": "Called the company, it is real"}).json()
    assert g["allowed"] and g["acknowledged_at"]
    assert client.get(f"/api/jobs/{j['id']}").json()["risk_gate"]["allowed"]
    assert not client.delete(f"/api/jobs/{j['id']}/risk-ack").json()["allowed"]
    ok = client.post("/api/jobs", json={"title": "Clean Job", "company": "Clean Co", "description": JD_EN}).json()
    assert client.post(f"/api/jobs/{ok['id']}/risk-ack", json={"note": "not needed"}).status_code == 409
    with session_scope() as s:
        assert s.query(AuditLog).filter(AuditLog.action == "job.risk_acknowledged").count() >= 1


def test_company_research_never_overlaps(client, engine_stopped):
    from app.core.engine import engine

    with session_scope() as s:
        c = Company(name="Overlap GmbH", norm_name="overlap test", evidence=[], flags=[], trust_reasons=[],
                    manual_checks={})
        s.add(c)
        s.flush()
        cid = c.id
        s.add(Task(agent="company_investigation", status="running", payload={}, idempotency_key="co-running"))
    try:
        tid, _ = engine.enqueue("company_investigation", {"company_ids": [cid]}, idempotency_key="co-2")
        with session_scope() as s:
            s.query(Task).filter(Task.status == "queued", Task.id != tid).update({"status": "failed"}, synchronize_session=False)
        assert engine._claim_next() is None
    finally:
        with session_scope() as s:
            s.query(Task).filter(Task.idempotency_key.in_(["co-running", "co-2"])).update(
                {"status": "failed"}, synchronize_session=False)


def test_startup_links_and_rescans_stored_vacancies(client):
    from app.services.companies import link_all

    with session_scope() as s:  # a vacancy stored before Phase 5 (no company, never scanned)
        j = Job(title="Paketagent (m/w/d)", company="Old Import GmbH", description="Als Paketagent nehmen Sie "
                "Pakete entgegen und versenden sie weiter. " * 5, status="active")
        s.add(j)
        s.flush()
        jid = j.id
    with session_scope() as s:
        assert link_all(s) >= 1
    with session_scope() as s:
        j = s.get(Job, jid)
        assert j.company_id and j.trust_level == "high_risk" and j.risk_flags[0]["code"] == "money_mule"
        j.risk_flags, j.trust_level = None, None  # rules improved since -> re-scanned on next start
    with session_scope() as s:
        link_all(s)
    with session_scope() as s:
        assert s.get(Job, jid).trust_level == "high_risk"
