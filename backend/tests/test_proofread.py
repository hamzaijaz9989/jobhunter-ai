"""Spelling/grammar check: report-only, offline checks + model findings that must quote the document."""
from app.llm.router import LLMResult
from app.services import proofread as P


def test_mechanical_checks():
    w = P.mechanical("I led the the outreach , and booked meetings.managed CRM. i also  ran demos (weekly.")
    text = " | ".join(w)
    assert "Repeated word: 'the the'" in text
    assert "Space before punctuation" in text and "Double space" in text
    assert "Lower-case 'i'" in text and "Unbalanced brackets" in text
    assert P.mechanical("Led outbound prospecting with Apollo.io and HubSpot. Booked 20 meetings.") == []


def test_ai_findings_must_quote_the_document(monkeypatch):
    reply = ('{"findings": [{"original": "recieved", "suggestion": "received", "reason": "spelling: ie/ei"},'
             '{"original": "not in the text", "suggestion": "x", "reason": "grammar"},'
             '{"original": "Apollo.io", "suggestion": "Apollo.io", "reason": "same"}]}')
    monkeypatch.setattr("app.llm.router.complete", lambda *a, **k: LLMResult(reply, "gemini", "m", 1))
    found, model = P.ai_proofread("I recieved positive feedback while using Apollo.io daily.")
    assert found == ["Spelling/grammar: 'recieved' → 'received' (spelling: ie/ei)"] and model == "gemini:m"


def test_check_survives_unavailable_model(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("no key")
    monkeypatch.setattr("app.llm.router.complete", boom)
    rep = P.check("Fine text here.", use_ai=True)
    assert rep["ai"] == [] and rep["ai_error"] and P.warnings(rep)[-1].startswith("AI proofreading unavailable")


def test_malformed_json_reply_falls_through_to_next_model(monkeypatch):
    from app.llm import router as R
    monkeypatch.setattr(R, "chain_for", lambda tier: ["gemini:a", "gemini:b"])
    replies = iter(['{"findings": [ {"original": "x" "bad"} ]}', '{"findings": []}'])
    monkeypatch.setitem(R.PROVIDERS, "gemini", lambda *a: next(replies))
    res = R.complete("extraction", "s", "p", expect_json=True)
    assert res.model == "b" and res.json() == {"findings": []}
