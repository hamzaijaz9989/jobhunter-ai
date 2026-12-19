"""The global capture key (default Ctrl+Alt+Z).

Off until you switch it on in Job Discovery; the choice is remembered (setting "capture_hotkey").
It exists only while JobHunter's backend runs (between START and STOP of the Control Center) and
reacts only to the key itself: it does not log keystrokes, it receives a single WM_HOTKEY message
from Windows when the combination is pressed.

Each press takes one capture of the window in front (see screen_capture). A short sound says
whether it worked: a "ding" when a post was read, the error sound when nothing readable was found.
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
from typing import Any

log = logging.getLogger("jobhunter.capture")

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
HOTKEY_ID = 0x4A48  # "JH"
KEYS = {"Z": 0x5A, "J": 0x4A, "K": 0x4B, "Q": 0x51, "S": 0x53}  # Ctrl+Alt+<key>
DEFAULT = {"enabled": False, "key": "Z"}


def _beep(ok: bool) -> None:
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_OK if ok else winsound.MB_ICONHAND)
    except Exception:  # noqa: BLE001
        pass


class HotkeyListener:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._tid: int | None = None
        self._ready = threading.Event()
        self.error: str | None = None
        self.key: str = DEFAULT["key"]
        self.last: dict[str, Any] | None = None
        self.count = 0

    @property
    def active(self) -> bool:
        return bool(self._thread and self._thread.is_alive() and self.error is None)

    def start(self, key: str = "Z") -> None:
        self.stop()
        if sys.platform != "win32":
            self.error = "The capture key works on Windows only."
            return
        self.key, self.error = key, None
        self._ready.clear()
        self._thread = threading.Thread(target=self._loop, args=(KEYS.get(key, KEYS["Z"]),),
                                        name="capture-hotkey", daemon=True)
        self._thread.start()
        self._ready.wait(3)

    def stop(self) -> None:
        if self._thread and self._thread.is_alive() and self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
            self._thread.join(3)
        self._thread, self._tid = None, None

    def _loop(self, vk: int) -> None:
        from ctypes import wintypes

        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, vk):
            self.error = (f"Ctrl+Alt+{self.key} is already used by another program. Choose another key.")
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    threading.Thread(target=self._capture, name="capture", daemon=True).start()
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)

    def _capture(self) -> None:
        from app.core.logs import activity
        from app.services.screen_capture import capture_once

        try:
            row = capture_once("hotkey")
            self.count += 1
            self.last = {"ok": True, "id": row["id"], "outcome": row["outcome"]}
            a = row["analysis"] or {}
            what = (a.get("titles") or ["post"])[0]
            activity(f"Screen capture: {row['outcome']} – {what}" + ("" if a.get("is_hiring") else " (no hiring wording)"),
                     source="capture")
            _beep(True)
        except Exception as e:  # noqa: BLE001 - a failed capture must never stop the listener
            self.last = {"ok": False, "error": str(e)[:300]}
            log.info("capture failed: %s", e)
            _beep(False)

    def status(self) -> dict[str, Any]:
        return {"active": self.active, "key": self.key, "combo": f"Ctrl+Alt+{self.key}", "error": self.error,
                "captures_this_session": self.count, "last": self.last}


listener = HotkeyListener()


def load_setting() -> dict[str, Any]:
    from app.db import session_scope
    from app.models import Setting

    with session_scope() as db:
        s = db.get(Setting, "capture_hotkey")
        return {**DEFAULT, **(s.value if s and isinstance(s.value, dict) else {})}


def save_setting(value: dict[str, Any]) -> None:
    from app.db import session_scope
    from app.models import Setting

    with session_scope() as db:
        s = db.get(Setting, "capture_hotkey")
        if s:
            s.value = value
        else:
            db.add(Setting(key="capture_hotkey", value=value))


def apply(value: dict[str, Any]) -> None:
    if value.get("enabled"):
        listener.start(value.get("key", "Z"))
    else:
        listener.stop()
        listener.error = None


def startup() -> None:
    try:
        apply(load_setting())
    except Exception as e:  # noqa: BLE001 - never block startup for this
        log.warning("capture hotkey not started: %s", e)
