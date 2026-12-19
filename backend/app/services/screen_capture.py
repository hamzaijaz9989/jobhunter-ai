"""Read hiring posts from your screen, only when you press the capture key.

How it works, and why it keeps your LinkedIn account safe:
- You scroll LinkedIn (or any site) yourself, in your own browser.
- When a hiring post is on screen you press the capture key (Ctrl+Alt+Z by default, set in the dashboard).
- JobHunter takes ONE screenshot of the window in front (not the whole desktop), reads the text with the
  OCR engine built into Windows (offline, on this laptop), and throws the image away. Only the text is kept.
- Nothing is sent to LinkedIn or anywhere else: no extension, no script in the page, no extra requests.
  To the website you are simply a person scrolling.

The text then goes through the same deterministic post analysis as a pasted post (recruiter_posts.analyse).
Nothing is added as a vacancy until you review it and click "Add as vacancy".
"""
from __future__ import annotations

import asyncio
import ctypes
import hashlib
import io
import logging
import re
import sys
import threading
from datetime import timedelta
from typing import Any

log = logging.getLogger("jobhunter.capture")

MAX_IMAGE_BYTES = 15 * 1024 * 1024
MERGE_WINDOW = timedelta(seconds=45)  # a tall post captured in two presses is joined

# LinkedIn / browser chrome that OCR picks up around a post: dropped line by line (exact matches only).
_UI_LINE = re.compile(
    r"(?i)^(?:like|comment|repost|send|share|follow|\+ ?follow|following|connect|message|save|"
    r"reactions?|celebrate|support|love|insightful|funny|promoted|edited|"
    r"(?:\.\.\.|…)?\s*(?:see )?more|show (?:more|less)|see translation|translate|"
    r"(?:(?:home|my network|jobs|messaging|notifications|me|for business|work)\b\s*)+|try premium.*|start a post|"
    r"video|photo|write article|sort by:?.*|"
    r"\d[\d,.]*\s*(?:k\s*)?(?:comments?|reposts?|reactions?|likes?|followers?|views?|impressions?)?(?:\s*[·•]\s*\d[\d,.]*\s*\w+)*|"
    r"(?:[\dlIO]{1,3}\s*(?:s|m|h|d|w|mo|yr)s?\s*[·•]?\s*(?:edited\s*[·•]?\s*)?[^\w\s]?)|"
    r"[·•|]+|[^\w@#]{1,3}|"
    r".{2,60}\s(?:likes|loves|celebrates|supports|commented on|reposted|finds this \w+|is interested in)(?: this)?)$")


class CaptureUnavailable(RuntimeError):
    """OCR or screen capture is not available on this computer."""


# ------------------------------------------------------------------ OCR (Windows.Media.Ocr, offline)
def ocr_status() -> dict[str, Any]:
    if sys.platform != "win32":
        return {"available": False, "error": "Screen capture uses the Windows OCR engine (Windows only)."}
    try:
        from winrt.windows.media.ocr import OcrEngine
        langs = [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
    except Exception as e:  # noqa: BLE001
        return {"available": False, "error": f"Windows OCR is not reachable ({e.__class__.__name__}). "
                                             "Run scripts/setup.ps1 again to install it."}
    if not langs:
        return {"available": False, "error": "No OCR language is installed in Windows. Add one under "
                                             "Settings → Time & language → Language (e.g. English)."}
    return {"available": True, "languages": langs}


async def _ocr_async(png: bytes) -> list[dict[str, Any]]:
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(png)
    await writer.store_async()
    await writer.flush_async()
    writer.detach_stream()
    stream.seek(0)
    bitmap = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()
    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise CaptureUnavailable("Windows OCR has no language for your user profile.")
    result = await engine.recognize_async(bitmap)
    lines = []
    for line in result.lines:
        rects = [w.bounding_rect for w in line.words]
        if not rects:
            continue
        lines.append({"text": line.text, "x0": min(r.x for r in rects), "y0": min(r.y for r in rects),
                      "x1": max(r.x + r.width for r in rects), "y1": max(r.y + r.height for r in rects)})
    return lines


def _prepare(img) -> tuple[bytes, float]:
    """Upscale small captures (OCR reads small screen text better at ~2x) and bound the size."""
    from PIL import Image
    from winrt.windows.media.ocr import OcrEngine

    img = img.convert("RGB")
    limit = int(OcrEngine.max_image_dimension or 2600)
    scale = 2.0 if max(img.size) * 2 <= limit else limit / max(img.size)
    if abs(scale - 1) > 0.05:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
    else:
        scale = 1.0
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue(), scale


def ocr_lines(img) -> list[dict[str, Any]]:
    """OCR a PIL image into lines with their box in the image's own pixels.
    Runs its own event loop (call from a worker thread, not from async code)."""
    st = ocr_status()
    if not st["available"]:
        raise CaptureUnavailable(st["error"])
    png, scale = _prepare(img)
    lines = asyncio.run(_ocr_async(png))
    for ln in lines:
        for k in ("x0", "y0", "x1", "y1"):
            ln[k] = ln[k] / scale
    return lines


def ocr_image(img) -> str:
    return "\n".join(ln["text"] for ln in ocr_lines(img))


def load_image(data: bytes):
    """Validate a pasted PNG/JPEG screenshot and open it in memory (never written to disk)."""
    from PIL import Image, UnidentifiedImageError

    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("image too large (max 15 MB)")
    if not (data.startswith(b"\x89PNG\r\n\x1a\n") or data.startswith(b"\xff\xd8\xff")):
        raise ValueError("only PNG or JPEG screenshots can be read")
    try:
        img = Image.open(io.BytesIO(data))
    except UnidentifiedImageError as e:
        raise ValueError("the image could not be read") from e
    if img.width * img.height > 40_000_000:
        raise ValueError("image dimensions too large")
    img.load()
    return img


# ------------------------------------------------------------------ screen grab (foreground window only)
def foreground_window() -> dict[str, Any]:
    """Bounds and title of the window in front. Only that window is captured, never the whole desktop."""
    if sys.platform != "win32":
        raise CaptureUnavailable("screen capture is Windows only")
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    try:
        user32.SetProcessDPIAware()  # real pixel coordinates on scaled displays
    except Exception:  # noqa: BLE001
        pass
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        raise CaptureUnavailable("no window is in front")
    rect = wintypes.RECT()
    # DWMWA_EXTENDED_FRAME_BOUNDS (9): the visible frame, without the invisible resize border
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    box = (rect.left, rect.top, rect.right, rect.bottom)
    if box[2] - box[0] < 50 or box[3] - box[1] < 50:
        raise CaptureUnavailable("the window in front is too small to read")
    return {"bbox": box, "title": buf.value[:200]}


def grab_foreground():
    from PIL import ImageGrab

    w = foreground_window()
    return ImageGrab.grab(bbox=w["bbox"], all_screens=True), w["title"]


# ------------------------------------------------------------------ text clean-up and merging
def clean_text(raw: str) -> str:
    """Drop the buttons, counters and menus OCR reads around a post; keep the post itself."""
    out: list[str] = []
    for line in (raw or "").splitlines():
        s = re.sub(r"\s+", " ", line).strip()
        if not s or _UI_LINE.match(s):
            continue
        s = re.sub(r"\s*(?:\.\.\.|…)\s*(?:see )?more$", "", s, flags=re.I)
        if out and out[-1] == s:
            continue
        out.append(s)
    return "\n".join(out).strip()


def norm_hash(text: str) -> str:
    return hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()


def merge_texts(prev: str, new: str) -> str | None:
    """Join two captures of one tall post when they overlap (>= 2 identical lines). None = different posts."""
    a, b = prev.splitlines(), new.splitlines()
    if not a or not b:
        return None
    norm = lambda s: re.sub(r"\W+", "", s.lower())  # noqa: E731 - OCR differs in punctuation between frames
    na, nb = [norm(x) for x in a], [norm(x) for x in b]
    sa = set(x for x in na if len(x) > 6)
    if set(x for x in nb if len(x) > 6) <= sa:
        return prev  # nothing new
    for k in range(min(len(a), len(b)), 1, -1):  # longest suffix of prev == prefix of new
        if na[-k:] == nb[:k] and sum(len(x) for x in na[-k:]) > 20:
            return "\n".join(a + b[k:])
    return None


_lock = threading.Lock()


def capture_once(source: str = "hotkey", image=None) -> dict[str, Any]:
    """Grab (or take the given image), OCR, clean and store one capture. Returns the stored row as a dict."""
    with _lock:  # one capture at a time
        title = None
        if image is None:
            image, title = grab_foreground()
        from app.services.post_layout import center_post

        lines, _info = center_post(image, ocr_lines(image))  # only the post card in the middle of the feed
        text = clean_text("\n".join(ln["text"] for ln in lines))
        del image  # the screenshot is never written to disk
        return store_capture(text, source=source, window_title=title)


def store_capture(text: str, *, source: str, window_title: str | None = None) -> dict[str, Any]:
    from sqlalchemy import select

    from app.db import session_scope, utcnow
    from app.models import PostCapture
    from app.services.recruiter_posts import analyse

    if len(text) < 20:
        raise ValueError("No readable post text in the capture. Make sure the post is visible and not covered.")
    now = utcnow()
    with session_scope() as db:
        h = norm_hash(text)
        same = db.scalar(select(PostCapture).where(PostCapture.text_hash == h))
        if same:
            same.updated_at = now
            return {**_row(same), "outcome": "duplicate"}
        last = db.scalar(select(PostCapture).where(PostCapture.status == "new").order_by(PostCapture.id.desc()))
        if last and last.source == source and now - last.updated_at <= MERGE_WINDOW:
            joined = merge_texts(last.text, text)
            if joined is not None:
                if joined != last.text:
                    last.text, last.text_hash = joined, norm_hash(joined)
                    last.analysis = analyse(joined)
                    last.parts += 1
                last.updated_at = now
                db.flush()
                return {**_row(last), "outcome": "merged"}
        row = PostCapture(text=text, text_hash=h, source=source, window_title=window_title,
                          analysis=analyse(text), status="new", parts=1, created_at=now, updated_at=now)
        db.add(row)
        db.flush()
        from app.services.linkedin_finder import credit_capture
        credit_capture(db)  # the search you opened just before found this post
        return {**_row(row), "outcome": "new"}


def _row(r) -> dict[str, Any]:
    return {"id": r.id, "text": r.text, "source": r.source, "window_title": r.window_title, "analysis": r.analysis,
            "status": r.status, "parts": r.parts, "task_id": r.task_id,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None}


row_dict = _row
