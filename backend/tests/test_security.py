"""Access control, host allow-list, secret store encryption, log redaction."""
from pathlib import Path

import pytest

from app.config import get_settings
from app.core.logs import redact
from app.core.secrets import SecretStore
from app.core.security import get_api_token


@pytest.fixture
def secured():
    s = get_settings()
    s.testing = False
    yield
    s.testing = True


def test_api_requires_session(client, secured):
    assert client.get("/api/health").status_code == 200  # public
    client.cookies.clear()
    assert client.get("/api/overview").status_code == 401
    assert client.post("/api/session/exchange", json={"token": "wrong"}).status_code == 401
    assert client.post("/api/session/exchange", json={"token": get_api_token()}).status_code == 200
    assert client.get("/api/overview").status_code == 200  # cookie now set
    client.cookies.clear()
    assert client.get("/api/overview", headers={"X-JobHunter-Token": get_api_token()}).status_code == 200


def test_foreign_host_rejected(client, secured):
    r = client.get("/api/health", headers={"host": "evil.example.com"})
    assert r.status_code == 400


def test_secret_store_dpapi_roundtrip(tmp_path: Path):
    store = SecretStore(path=tmp_path / "s.bin", testing=False)  # real Windows DPAPI
    store.set("anthropic_api_key", "sk-test-123")
    raw = (tmp_path / "s.bin").read_bytes()
    assert b"sk-test-123" not in raw  # encrypted at rest
    assert store.get("anthropic_api_key") == "sk-test-123"
    assert store.status()["anthropic_api_key"] is True
    assert store.delete("anthropic_api_key") and store.get("anthropic_api_key") is None


def test_secrets_api_never_returns_values(client):
    client.put("/api/settings/secrets/gemini_api_key", json={"value": "AIza-secret"})
    body = client.get("/api/settings/secrets").text
    assert "AIza-secret" not in body
    assert client.put("/api/settings/secrets/../../etc", json={"value": "x"}).status_code >= 400
    client.delete("/api/settings/secrets/gemini_api_key")


def test_redaction():
    out = redact({"api_key": "x", "nested": {"Authorization": "Bearer y", "ok": 1}, "list": [{"token": "z"}]})
    assert out == {"api_key": "***", "nested": {"Authorization": "***", "ok": 1}, "list": [{"token": "***"}]}


def test_model_routing_validation(client):
    assert client.put("/api/settings/models", json={"reasoning": "bogus"}).status_code == 400
    r = client.put("/api/settings/models", json={"classification": "ollama:qwen2.5:3b"})
    assert r.status_code == 200 and r.json()["routing"]["classification"] == "ollama:qwen2.5:3b"
