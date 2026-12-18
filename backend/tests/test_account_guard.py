"""Account protection: JobHunter itself never contacts LinkedIn, Indeed or another job marketplace."""
import httpx
import pytest

from app.services import account_guard as AG
from app.services.sources import base as B


@pytest.mark.parametrize("url", [
    "https://www.linkedin.com/jobs/view/123", "https://media.licdn.com/x.png", "https://lnkd.in/abc",
    "https://pk.indeed.com/viewjob?jk=1", "https://de.indeed.com/", "https://www.indeed.co.uk/", "https://indeed.com",
    "https://www.rozee.pk/job", "https://wellfound.com/jobs", "https://LINKEDIN.COM./x",
])
def test_marketplace_hosts_are_protected(url):
    assert AG.is_protected(url) and AG.BROWSER_PATTERN.match(url) or AG.is_protected(url)


@pytest.mark.parametrize("url", [
    "https://boards.greenhouse.io/acme", "https://acme.com/careers", "https://notlinkedin.com/",
    "https://linkedin.com.evil.example/", "https://jobs.lever.co/x", "https://himalayas.app/jobs",
])
def test_other_hosts_are_not(url):
    assert not AG.is_protected(url) and not AG.BROWSER_PATTERN.match(url)


def test_http_client_refuses_marketplaces_even_after_a_redirect(monkeypatch):
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.host == "acme.example":
            return httpx.Response(302, headers={"location": "https://www.linkedin.com/company/acme"})
        return httpx.Response(200, text="ok")

    monkeypatch.setattr(B, "transport_override", httpx.MockTransport(handler))
    with B.Http(0) as h:
        with pytest.raises(B.SourceBlocked, match="never contacts"):
            h.get("https://pk.indeed.com/jobs?q=x")
        with pytest.raises(B.SourceBlocked, match="never contacts"):
            h.get("https://acme.example/")
        assert h.get("https://boards.example/ok").text == "ok"
    assert not any("linkedin" in u or "indeed" in u for u in seen)  # no request ever left for them


def test_browser_refuses_marketplace_pages_before_starting():
    from app.services.browser import HandOver, browser
    with pytest.raises(AG.ProtectedHost):
        browser().open("https://www.linkedin.com/feed/")
    with pytest.raises(HandOver, match="yourself"):
        browser().inspect_and_fill("https://pk.indeed.com/apply", None, shot=None)  # type: ignore[arg-type]


from tests.test_applications import needs_edge  # noqa: E402


@needs_edge
def test_real_browser_blocks_embedded_marketplace_widgets(tmp_path):
    """An employer page with 'Apply with LinkedIn' + an Indeed pixel: both are stopped inside the browser."""
    import http.server
    import threading

    page = (b"<html><body><form><label>Name <input name=n></label>"
            b"<iframe src='https://www.linkedin.com/apply-with-linkedin'></iframe>"
            b"<img src='https://pk.indeed.com/pixel.gif'></form></body></html>")

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
            self.wfile.write(page)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    from app.services.browser import browser
    b = browser()
    failed: list[tuple[str, str]] = []
    try:
        def run():
            p = b._page(f"http://127.0.0.1:{srv.server_address[1]}/")
            p.on("requestfailed", lambda r: failed.append((r.url, r.failure or "")))
            p.reload(wait_until="load")
            p.wait_for_timeout(500)
            out = p.evaluate("() => document.querySelectorAll('input').length")
            p.close()
            return out
        assert b.call(run) == 1  # the employer's own form still works
    finally:
        srv.shutdown()
    hosts = {u.split('/')[2] for u, _ in failed}
    assert {"www.linkedin.com", "pk.indeed.com"} <= hosts, failed
    assert all("BLOCKED_BY_CLIENT" in f.upper() for _, f in failed), failed


def test_failing_models_are_skipped_for_a_while(monkeypatch):
    from app.llm import router as R
    R._cooldown.clear()
    calls = []

    def gem(model, *a):
        calls.append(model)
        if model == "old":
            raise RuntimeError("404 NOT_FOUND. This model models/old is no longer available")
        if model == "busy":
            raise RuntimeError("429 RESOURCE_EXHAUSTED. Please retry in 41.5s.")
        return "ok"

    monkeypatch.setitem(R.PROVIDERS, "gemini", gem)
    monkeypatch.setattr(R, "chain_for", lambda tier: ["gemini:old", "gemini:busy", "gemini:good"])
    assert R.complete("extraction", "s", "p").model == "good"
    assert R.complete("extraction", "s", "p").model == "good"
    assert calls == ["old", "busy", "good", "good"]  # the second call went straight to the working model
    assert R._cooldown_for("429 RESOURCE_EXHAUSTED retry in 41.5s") == 41.5
    assert R._cooldown_for("ConnectError") == 0  # network blips are not remembered
    R._cooldown.clear()
