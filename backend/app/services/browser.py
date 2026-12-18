"""JobHunter's own browser window (Playwright driving your installed Chrome (or Edge)).

* Separate profile in data/browser-profile: your sign-ins there are kept between runs, never shared
  with your normal browser, and JobHunter never sees or stores your passwords (you type them yourself).
* All Playwright work runs on ONE dedicated thread (Playwright's sync API is single-threaded).
* Used for: opening sign-in pages and listings for you, and filling / submitting EMPLOYER application
  forms you approved. Marketplace sites (LinkedIn, Indeed, ...) are never automated: only opened.
* CAPTCHAs, sign-in walls and multi-step forms are handed over to you, never worked around.
"""
from __future__ import annotations

import queue
import threading
import time
from concurrent.futures import Future
from pathlib import Path
from typing import Any, Callable

from app.config import get_settings
from app.services.form_fill import confirmation_in, fingerprint

FIELDS_JS = r"""() => {
  const vis = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const clean = t => (t || '').replace(/\s+/g, ' ').trim().slice(0, 300);
  const labelOf = el => {
    let t = '';
    const lb = el.getAttribute('aria-labelledby');
    if (lb) t = lb.split(/\s+/).map(i => (document.getElementById(i) || {}).innerText || '').join(' ');
    if (!t && el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) t = l.innerText; }
    if (!t) { const l = el.closest('label'); if (l) t = l.innerText; }
    if (!t) t = el.getAttribute('aria-label') || '';
    if (!t) { let p = el.parentElement;
      for (let i = 0; i < 3 && p && !t; i++) { const c = p.querySelector('label, legend'); if (c && !c.contains(el)) t = c.innerText; p = p.parentElement; } }
    return clean(t);
  };
  const out = []; const groups = {}; let n = 0;
  for (const el of document.querySelectorAll('input, select, textarea')) {
    let type = el.tagName === 'INPUT' ? (el.getAttribute('type') || 'text').toLowerCase() : el.tagName.toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset'].includes(type) || el.disabled) continue;
    if (type !== 'file' && !vis(el)) continue;
    const req = el.required || el.getAttribute('aria-required') === 'true';
    if (type === 'radio') {
      const g = el.name || ('radio' + n);
      if (!groups[g]) {
        const fs = el.closest('fieldset'); const rg = el.closest('[role=radiogroup]');
        const gl = clean((fs && fs.querySelector('legend') && fs.querySelector('legend').innerText) ||
                         (rg && (rg.getAttribute('aria-label') || '')) || g);
        groups[g] = { jid: 'jh-' + (n++), kind: 'radio', name: g, label: gl, required: false, options: [] };
        out.push(groups[g]);
      }
      el.setAttribute('data-jh-id', groups[g].jid);
      groups[g].options.push({ value: el.value, text: labelOf(el) });
      groups[g].required = groups[g].required || req;
      continue;
    }
    const jid = 'jh-' + (n++); el.setAttribute('data-jh-id', jid);
    const label = labelOf(el);
    const f = { jid, kind: type, name: el.name || '', id: el.id || '', label, placeholder: el.getAttribute('placeholder') || '',
      autocomplete: el.getAttribute('autocomplete') || '', required: req || /\*\s*$/.test(label), accept: el.getAttribute('accept') || '' };
    if (el.tagName === 'SELECT') { f.kind = 'select'; f.options = [...el.options].map(o => ({ value: o.value, text: o.text.trim() })).filter(o => o.text); }
    if (el.tagName === 'TEXTAREA') f.kind = 'textarea';
    out.push(f);
  }
  return out;
}"""

STATE_JS = r"""() => {
  const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const widgets = [...document.querySelectorAll('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], ' +
    'iframe[src*="challenges.cloudflare.com"], .g-recaptcha, .h-captcha, .cf-turnstile')]
    .filter(e => vis(e) && !/size=invisible/.test(e.getAttribute('src') || '') && e.getAttribute('data-size') !== 'invisible');
  const errs = [...document.querySelectorAll('[aria-invalid="true"], .error, .errors, .invalid-feedback, [role=alert], ' +
    '.field-error, .error-message')].filter(vis).map(e => (e.innerText || '').trim()).filter(Boolean).slice(0, 10);
  return { captcha: widgets.length > 0, password: !!document.querySelector('input[type=password]'),
           title: document.title, url: location.href, text: (document.body ? document.body.innerText : '').slice(0, 30000),
           errors: errs };
}"""

SUBMIT_JS = r"""(jid) => {
  const vis = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const el = jid ? document.querySelector('[data-jh-id="' + jid + '"]') : null;
  const scope = (el && (el.form || el.closest('form'))) || document;
  const txt = b => (b.innerText || b.value || '').trim();
  const bad = /linkedin|indeed|xing|google|upload|hochladen|entfernen|remove|cancel|abbrechen|back|zur.ck/i;
  const ok = /submit|apply|send|bewerb|absenden|senden|abschicken|.bermitteln/i;
  const c = [...scope.querySelectorAll('button, input[type=submit]')].filter(b => vis(b) && !b.disabled && !bad.test(txt(b)));
  const b = c.find(b => b.type === 'submit' && ok.test(txt(b))) || c.find(b => b.type === 'submit') || c.find(b => ok.test(txt(b)));
  if (!b) return null;
  b.setAttribute('data-jh-submit', '1');
  return txt(b).slice(0, 80) || 'submit';
}"""


_USER_BROWSERS = {
    "chrome": [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
               r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
               "%LOCALAPPDATA%\\Google\\Chrome\\Application\\chrome.exe"],
    "msedge": [r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
               r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"],
}


def open_in_user_browser(url: str) -> dict[str, Any]:
    """Open a page in YOUR everyday browser (normal profile, your own sign-ins), not in the automated window.

    Sites such as Google refuse sign-in inside a browser that software controls, so sign-ins and
    "apply yourself" pages go here. JobHunter cannot see or read anything in this window."""
    import os
    import subprocess
    import webbrowser

    if not url.lower().startswith(("https://", "http://")):
        raise ValueError("only web addresses can be opened")
    channel = get_settings().browser_channel
    for cand in _USER_BROWSERS.get(channel, []):
        exe = os.path.expandvars(cand)
        if Path(exe).is_file():
            subprocess.Popen([exe, url], close_fds=True)  # noqa: S603 - fixed local browser, URL as one argument
            return {"url": url, "opened_in": channel}
    if not webbrowser.open(url):
        raise BrowserUnavailable("could not open your browser")
    return {"url": url, "opened_in": "default"}


class BrowserUnavailable(Exception):
    pass


class HandOver(Exception):
    """The page needs a human (CAPTCHA, sign-in, unexpected step). Window stays open for you."""


class SubmitUncertain(Exception):
    """Something failed AFTER the submit button was clicked: the application may or may not have arrived."""


class BrowserService:
    def __init__(self) -> None:
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ctx: Any = None
        self._lock = threading.Lock()
        self.last_error: str | None = None

    # ------------------------------------------------------------ thread plumbing
    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._loop, name="jobhunter-browser", daemon=True)
            self._thread.start()

    def _loop(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:  # pragma: no cover
            while True:
                fn, fut = self._q.get()
                if fn is None:
                    return
                fut.set_exception(BrowserUnavailable("Playwright is not installed (run scripts/setup.ps1)"))
        with sync_playwright() as pw:
            self._pw = pw
            while True:
                fn, fut = self._q.get()
                if fn is None:
                    break
                try:
                    fut.set_result(fn())
                except BaseException as e:  # noqa: BLE001 - delivered to the caller
                    fut.set_exception(e)
            if self._ctx:
                try:
                    self._ctx.close()
                except Exception:  # noqa: BLE001
                    pass
                self._ctx = None

    def call(self, fn: Callable[[], Any], timeout: float | None = None) -> Any:
        self._ensure_thread()
        fut: Future = Future()
        self._q.put((fn, fut))
        return fut.result(timeout or get_settings().browser_timeout_s * 4)

    def shutdown(self) -> None:
        if self._thread and self._thread.is_alive():
            self._q.put((None, None))
            self._thread.join(10)

    # ------------------------------------------------------------ browser (runs on the browser thread)
    def _context(self):
        if self._ctx is not None:
            try:
                self._ctx.pages  # noqa: B018 - raises if closed
                return self._ctx
            except Exception:  # noqa: BLE001
                self._ctx = None
        s = get_settings()
        s.browser_profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(s.browser_profile_dir), channel=s.browser_channel, headless=s.browser_headless,
                accept_downloads=False, viewport=None if not s.browser_headless else {"width": 1280, "height": 900},
                args=["--no-first-run", "--no-default-browser-check"])
        except Exception as e:
            self.last_error = str(e)[:300]
            raise BrowserUnavailable(f"could not start {s.browser_channel}: {str(e)[:200]}") from e
        from app.services.account_guard import BROWSER_PATTERN
        # account protection: nothing in this automated window ever reaches LinkedIn / Indeed
        self._ctx.route(BROWSER_PATTERN, lambda route: route.abort("blockedbyclient"))
        self._ctx.on("close", lambda *_: setattr(self, "_ctx", None))
        self._ctx.set_default_timeout(s.browser_timeout_s * 1000)
        return self._ctx

    def _page(self, url: str, reuse_blank: bool = True):
        ctx = self._context()
        blank = [p for p in ctx.pages if p.url in ("about:blank", "")] if reuse_blank else []
        try:
            page = blank[0] if blank else ctx.new_page()
        except Exception:  # noqa: BLE001 - window closed by you since the last use: start it again once
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
            self._ctx = None
            page = self._context().new_page()
        try:
            page.goto(url, wait_until="domcontentloaded")
        except Exception as e:  # noqa: BLE001 - you closed the window meanwhile: reopen it once
            if "closed" not in str(e).lower():
                raise
            self._ctx = None
            page = self._context().new_page()
            page.goto(url, wait_until="domcontentloaded")
        try:
            page.wait_for_load_state("networkidle", timeout=8000)
        except Exception:  # noqa: BLE001 - busy pages never go idle
            pass
        return page

    # ------------------------------------------------------------ public operations
    def status(self) -> dict[str, Any]:
        import importlib.util

        installed = importlib.util.find_spec("playwright") is not None
        s = get_settings()
        return {"installed": installed, "channel": s.browser_channel, "running": self._ctx is not None,
                "profile_dir": "data/browser-profile", "last_error": self.last_error}

    def open(self, url: str) -> dict[str, Any]:
        """Open a page for YOU (sign-in, a listing to apply on yourself). Nothing is clicked or typed."""
        from app.services.account_guard import check
        check(url)

        def run():
            p = self._page(url)
            try:
                p.bring_to_front()
            except Exception:  # noqa: BLE001 - cosmetic only
                pass
            return {"url": p.url, "title": p.title()}
        return self.call(run)

    def inspect_and_fill(self, url: str, planned: list[dict] | None, shot: Path, *, submit: bool = False,
                         expected_fp: str | None = None, result_shot: Path | None = None) -> dict[str, Any]:
        """Open the form, read its fields; with `planned`, fill them; with submit=True, also send it.

        Returns {fields, fingerprint, state, screenshot, [result]} or raises HandOver."""
        from app.services.account_guard import ProtectedHost, check
        try:
            check(url)
        except ProtectedHost as e:
            raise HandOver(f"{e}. Apply there yourself in your own browser.") from e
        def run():
            page = self._page(url)
            st = page.evaluate(STATE_JS)
            fields = page.evaluate(FIELDS_JS)
            if st["password"] and len([f for f in fields if f["kind"] != "password"]) <= 3:
                raise HandOver("This page asks you to sign in. Sign in in the JobHunter browser window, then prepare again.")
            if not fields:
                raise HandOver("No application form found on this page (it may open after a click or a sign-in). "
                               "Continue in the JobHunter browser window yourself.")
            fp = fingerprint(fields)
            if expected_fp and fp != expected_fp:
                raise HandOver("The form changed since you approved it. Review the new fields and approve again.")
            out: dict[str, Any] = {"fields": fields, "fingerprint": fp, "state": {k: st[k] for k in ("captcha", "title", "url")}}
            if planned is not None:
                self._fill(page, planned)
                page.screenshot(path=str(shot), full_page=True)
                out["screenshot"] = str(shot)
            if not submit:
                page.close()
                return out
            if page.evaluate(STATE_JS)["captcha"]:
                page.bring_to_front()
                raise HandOver("This form has a CAPTCHA. JobHunter filled in everything you approved; solve the "
                               "CAPTCHA and press the form's submit button yourself, then click “I submitted it”.")
            label = page.evaluate(SUBMIT_JS, planned[0]["jid"] if planned else None)
            if not label:
                page.bring_to_front()
                raise HandOver("No submit button found. Check the filled form in the JobHunter window and submit it yourself.")
            before = page.url
            page.locator('[data-jh-submit="1"]').first.click()
            try:
                return self._after_submit(page, out, label, before, fp, result_shot)
            except Exception as e:  # noqa: BLE001
                raise SubmitUncertain(f"the submit button was clicked, then reading the result failed: {str(e)[:200]}") from e
        return self.call(run)

    @staticmethod
    def _after_submit(page, out: dict, label: str, before: str, fp: str, result_shot: Path | None) -> dict:
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:  # noqa: BLE001
                pass
            time.sleep(1.0)
            after = page.evaluate(STATE_JS)
            if result_shot:
                page.screenshot(path=str(result_shot), full_page=True)
            conf = confirmation_in(after["text"])
            new_fields = [] if conf else page.evaluate(FIELDS_JS)
            out["result"] = {"clicked": label, "url_before": before, "url_after": after["url"], "title": after["title"],
                             "confirmation": conf, "errors": after["errors"],
                             "form_still_there": bool(new_fields) and fingerprint(new_fields) == fp,
                             "new_step": bool(new_fields) and fingerprint(new_fields) != fp,
                             "captcha_after": after["captcha"], "text_excerpt": after["text"][:1500]}
            if not conf:
                page.bring_to_front()  # leave it open for you
            return out

    @staticmethod
    def _fill(page, planned: list[dict]) -> None:
        for f in planned:
            v = f.get("value")
            if v in (None, "") and f["kind"] not in ("checkbox",):
                continue
            loc = page.locator(f'[data-jh-id="{f["jid"]}"]')
            k = f["kind"]
            if k == "file":
                if Path(str(v)).is_file():
                    loc.first.set_input_files(str(v))
            elif k == "select":
                try:
                    loc.first.select_option(value=str(v))
                except Exception:  # noqa: BLE001
                    loc.first.select_option(label=str(v))
            elif k == "checkbox":
                if v is True:
                    loc.first.check()
            elif k == "radio":
                page.locator(f'[data-jh-id="{f["jid"]}"][value="{v}"]').first.check()
            else:
                loc.first.fill(str(v))


_service: BrowserService | None = None


def browser() -> BrowserService:
    global _service
    if _service is None:
        _service = BrowserService()
    return _service
