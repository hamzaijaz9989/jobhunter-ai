"""Screen capture of hiring posts: real Windows OCR on rendered images, joining tall posts, the capture key,
and the same recipient rules as pasted posts. No real screen content is captured in these tests."""
import ctypes
import io
import sys
import time

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.services import capture_hotkey, screen_capture
from app.services.screen_capture import clean_text, merge_texts, ocr_status
from tests.test_applications import _wait, vp  # noqa: F401

pytestmark = pytest.mark.skipif(sys.platform != "win32" or not ocr_status()["available"],
                                reason="Windows OCR not available")

POST = ["Home   My Network   Jobs   Messaging   Notifications", "Example Recruiter", "Talent Partner at Quillstone Systems",
        "3d • Edited", "We're hiring a Cyber Security Analyst to join our team in Karachi!",
        "Requirements: 2+ years SOC experience, Splunk, incident response.",
        "Interested candidates send your CV to jobs@quillstone.io", "#hiring #infosec", "…see more",
        "245", "18 comments • 4 reposts", "Like", "Comment", "Repost", "Send"]


def _img(lines: list[str], w: int = 760) -> Image.Image:
    img = Image.new("RGB", (w, 30 + 24 * len(lines)), "white")
    d = ImageDraw.Draw(img)
    f = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 14)
    for i, line in enumerate(lines):
        d.text((20, 15 + 24 * i), line, fill=(25, 25, 25), font=f)
    return img


def _png(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def test_clean_text_drops_linkedin_buttons_and_counters():
    raw = "\n".join(POST + ["lw • Edited", "IOh •"])
    c = clean_text(raw)
    for noise in ("Like", "Repost", "18 comments", "245", "Messaging", "see more", "Edited", "lw", "IOh"):
        assert noise not in c.splitlines() and noise not in c, noise
    assert "We're hiring a Cyber Security Analyst" in c and "jobs@quillstone.io" in c


def test_merge_joins_two_overlapping_captures_only():
    top = "Hiring: Data Analyst\nCompany: Lumen Grid\nRequirements:\n- SQL and Python\n- Power BI dashboards"
    bottom = "- SQL and Python\n- Power BI dashboards\nSend your CV to talent@lumengrid.com"
    assert merge_texts(top, bottom).endswith("Send your CV to talent@lumengrid.com")
    assert merge_texts(top, bottom).count("Power BI") == 1
    assert merge_texts(top, "We need a React developer in Lahore\nApply at hr@other.pk") is None
    assert merge_texts(top, "- SQL and Python\n- Power BI dashboards") == top  # nothing new


def test_pasted_screenshot_is_read_and_analysed(client):
    r = client.post("/api/captures/image", files={"file": ("s.png", _png(_img(POST)), "image/png")})
    assert r.status_code == 200, r.text
    c = r.json()
    a = c["analysis"]
    assert c["outcome"] == "new" and c["source"] == "paste"
    assert a["is_hiring"] and a["titles"] == ["Cyber Security Analyst"]
    assert a["emails"] == ["jobs@quillstone.io"] and "Karachi" in a["locations"]
    assert any(x["name"] == "Quillstone Systems" for x in a["companies"])
    again = client.post("/api/captures/image", files={"file": ("s.png", _png(_img(POST)), "image/png")})
    assert again.json()["outcome"] == "duplicate" and again.json()["id"] == c["id"]
    assert any(x["id"] == c["id"] for x in client.get("/api/captures").json())


def test_paste_rejects_non_images_and_blank_screens(client):
    bad = client.post("/api/captures/image", files={"file": ("x.png", b"<script>alert(1)</script>", "image/png")})
    assert bad.status_code == 400
    blank = client.post("/api/captures/image", files={"file": ("b.png", _png(Image.new("RGB", (400, 300), "white")), "image/png")})
    assert blank.status_code == 422 and "No readable post text" in blank.json()["detail"]


def test_tall_post_in_two_presses_is_joined(client):
    top = ["We're hiring a Machine Learning Engineer at Fernwood Analytics", "Location: Remote",
           "Requirements:", "- 3+ years Python and PyTorch", "- MLOps on AWS"]
    bottom = ["- 3+ years Python and PyTorch", "- MLOps on AWS", "Send your resume to ml-hiring@fernwood.ai"]
    a = client.post("/api/captures/image", files={"file": ("a.png", _png(_img(top)), "image/png")}).json()
    b = client.post("/api/captures/image", files={"file": ("b.png", _png(_img(bottom)), "image/png")}).json()
    assert b["outcome"] == "merged" and b["id"] == a["id"] and b["parts"] == 2
    assert b["analysis"]["emails"] == ["ml-hiring@fernwood.ai"] and b["text"].count("PyTorch") == 1


def test_capture_becomes_vacancy_with_the_same_rules(client, vp, engine_stopped):  # noqa: F811
    lines = ["We're hiring a Business Analyst at Harbor Peak Consulting", "Location: Islamabad",
             "Send your CV to careers@harborpeak.pk"]
    c = client.post("/api/captures/image", files={"file": ("c.png", _png(_img(lines)), "image/png")}).json()
    bad = client.post(f"/api/captures/{c['id']}/add", json={"title": "Business Analyst", "company": "Harbor Peak Consulting",
                                                         "recipient": "hr@harborpeak.pk"})
    assert bad.status_code == 400 and "not in the post" in bad.json()["detail"]
    # OCR misread? You correct the text, it is analysed again
    fixed = client.patch(f"/api/captures/{c['id']}", json={"text": c["text"] + "\nOr careers2@harborpeak.pk"}).json()
    assert "careers2@harborpeak.pk" in fixed["analysis"]["emails"]
    r = client.post(f"/api/captures/{c['id']}/add", json={"title": "Business Analyst", "company": "Harbor Peak Consulting",
                                                       "location": "Islamabad", "recipient": "careers@harborpeak.pk"})
    assert r.status_code == 200, r.text
    assert r.json()["capture"]["status"] == "added"
    assert client.post(f"/api/captures/{c['id']}/add", json={"title": "x y", "company": "z"}).status_code == 409
    client.post("/api/system/start")
    t = _wait(client, r.json()["task_id"])
    client.post("/api/system/stop", json={"reason": "test"})
    assert t["status"] == "completed", t.get("error")
    assert all(x["id"] != c["id"] for x in client.get("/api/captures").json())  # no longer "to review"


def test_capture_key_press_takes_one_capture(client, monkeypatch):
    """The real key registration with Windows; the key press is simulated by posting WM_HOTKEY to the listener
    (no keystrokes are injected) and the screen grab is replaced by a rendered post."""
    lines = ["Now hiring: Cloud Support Engineer at Brookvale Tech", "Remote, Pakistan",
             "Send your resume to people@brookvale.dev"]
    monkeypatch.setattr(screen_capture, "grab_foreground", lambda: (_img(lines), "Feed | LinkedIn"))
    st = client.put("/api/captures/hotkey", json={"enabled": True, "key": "Z"}).json()
    try:
        if st["hotkey"]["error"]:
            pytest.skip(st["hotkey"]["error"])  # another program already owns Ctrl+Alt+Z
        assert st["hotkey"]["active"] and st["setting"] == {"enabled": True, "key": "Z"}
        before = capture_hotkey.listener.count
        ctypes.windll.user32.PostThreadMessageW(capture_hotkey.listener._tid, capture_hotkey.WM_HOTKEY,
                                                capture_hotkey.HOTKEY_ID, 0)
        for _ in range(50):
            if capture_hotkey.listener.count > before:
                break
            time.sleep(0.1)
        assert capture_hotkey.listener.last["ok"], capture_hotkey.listener.last
        rows = client.get("/api/captures").json()
        row = next(x for x in rows if x["id"] == capture_hotkey.listener.last["id"])
        assert row["source"] == "hotkey" and row["window_title"] == "Feed | LinkedIn"
        assert row["analysis"]["emails"] == ["people@brookvale.dev"]
    finally:
        off = client.put("/api/captures/hotkey", json={"enabled": False, "key": "Z"}).json()
    assert not off["hotkey"]["active"] and off["setting"]["enabled"] is False


def test_capture_makes_no_network_requests(client, monkeypatch):
    import httpx

    def boom(*a, **k):
        raise AssertionError("screen capture must not use the network")
    monkeypatch.setattr(httpx.Client, "send", boom)
    monkeypatch.setattr(httpx.AsyncClient, "send", boom)
    r = client.post("/api/captures/image", files={"file": ("n.png", _png(_img(["We're hiring a QA Engineer at Tidewater Apps",
                                                                                "Email qa@tidewater.app"])), "image/png")})
    assert r.status_code == 200, r.text


def test_clear_removes_captured_text(client):
    client.post("/api/captures/image", files={"file": ("d.png", _png(_img(["We're hiring a Sales Executive at Ostara Foods",
                                                                           "Email sales@ostara.pk"])), "image/png")})
    n = client.delete("/api/captures?status=new,dismissed").json()["deleted"]
    assert n >= 1 and client.get("/api/captures").json() == []
