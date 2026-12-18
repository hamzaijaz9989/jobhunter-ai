"""JobHunter AI - Local Control Center (START / STOP).

* Nothing runs until you press START JOBHUNTER. No Windows autostart is ever configured.
* START: launches the backend on 127.0.0.1 (if not already up), starts the agent
  engine, and opens the dashboard with a one-time session token.
* STOP: gracefully stops the engine (in-flight work is checkpointed and recorded),
  then shuts the backend down.
* Closing this window while running performs STOP first.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from tkinter import messagebox

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DATA = ROOT / "data"
PY = BACKEND / ".venv" / "Scripts" / "python.exe"
HOST, PORT = "127.0.0.1", int(os.environ.get("JOBHUNTER_PORT", "8765"))
BASE = f"http://{HOST}:{PORT}"
CREATE_NO_WINDOW = 0x08000000

BG, CARD, TEXT, MUTED = "#0f1424", "#1a2035", "#f2f4fa", "#9aa1b5"
GREEN, RED, AMBER, GREY = "#10b981", "#ef4444", "#f59e0b", "#4b5368"


def token() -> str | None:
    p = DATA / "api_token.txt"
    return p.read_text(encoding="utf-8").strip() if p.exists() else None


def call(method: str, path: str, body: dict | None = None, timeout: float = 5) -> dict | None:
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body or {}).encode() if method != "GET" else None,
                                 headers={"Content-Type": "application/json", "X-JobHunter-Token": token() or ""})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")
    except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError):
        return None


class ControlCenter:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.busy = False
        self.ui_q: queue.Queue = queue.Queue()  # worker threads never touch Tk directly
        self.root = tk.Tk()
        self.root.title("JobHunter AI - Control Center")
        self.root.configure(bg=BG)
        self.root.geometry("520x600")
        self.root.minsize(480, 560)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self._drain()
        self.refresh()

    def ui(self, fn) -> None:
        """Schedule fn on the Tk thread (thread-safe)."""
        self.ui_q.put(fn)

    def _drain(self) -> None:
        try:
            while True:
                self.ui_q.get_nowait()()
        except queue.Empty:
            pass
        self.root.after(100, self._drain)

    # ------------------------------------------------------------------ UI
    def _build(self) -> None:
        f = ("Segoe UI", 10)
        tk.Label(self.root, text="JobHunter AI", bg=BG, fg=TEXT, font=("Segoe UI Semibold", 18)).pack(pady=(18, 0))
        tk.Label(self.root, text="Runs only while you keep it started", bg=BG, fg=MUTED, font=f).pack()

        self.state_lbl = tk.Label(self.root, text="●  STOPPED", bg=BG, fg=GREY, font=("Segoe UI Semibold", 12))
        self.state_lbl.pack(pady=(14, 8))

        btns = tk.Frame(self.root, bg=BG)
        btns.pack(pady=4)
        self.start_btn = tk.Button(btns, text="START JOBHUNTER", command=self.start, bg=GREEN, fg="white",
                                   activebackground="#0b8459", relief="flat", font=("Segoe UI Semibold", 11),
                                   padx=18, pady=10, cursor="hand2")
        self.stop_btn = tk.Button(btns, text="STOP JOBHUNTER", command=self.stop, bg=RED, fg="white",
                                  activebackground="#b83636", relief="flat", font=("Segoe UI Semibold", 11),
                                  padx=18, pady=10, cursor="hand2")
        self.start_btn.grid(row=0, column=0, padx=6)
        self.stop_btn.grid(row=0, column=1, padx=6)
        self.open_btn = tk.Button(self.root, text="Open dashboard", command=self.open_dashboard, bg=CARD, fg=TEXT,
                                  relief="flat", font=f, padx=10, pady=4, cursor="hand2")
        self.open_btn.pack(pady=(8, 0))
        self.backup_btn = tk.Button(self.root, text="Back up my data", command=self.backup, bg=CARD, fg=TEXT,
                                    relief="flat", font=f, padx=10, pady=4, cursor="hand2")
        self.backup_btn.pack(pady=(6, 10))

        card = tk.Frame(self.root, bg=CARD, padx=14, pady=10)
        card.pack(fill="x", padx=18)
        tk.Label(card, text="SERVICES", bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.svc_frame = tk.Frame(card, bg=CARD)
        self.svc_frame.pack(fill="x")

        card2 = tk.Frame(self.root, bg=CARD, padx=14, pady=10)
        card2.pack(fill="both", expand=True, padx=18, pady=12)
        tk.Label(card2, text="AGENT ACTIVITY", bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).pack(anchor="w")
        self.activity = tk.Text(card2, bg=CARD, fg=TEXT, relief="flat", font=("Consolas", 9), height=10,
                                wrap="word", state="disabled", highlightthickness=0)
        self.activity.tag_config("error", foreground="#fca5a5")
        self.activity.tag_config("warning", foreground="#fcd34d")
        self.activity.tag_config("ts", foreground=MUTED)
        self.activity.pack(fill="both", expand=True)

    def _svc_rows(self, rows: list[tuple[str, str, str]]) -> None:
        for w in self.svc_frame.winfo_children():
            w.destroy()
        for name, color, detail in rows:
            r = tk.Frame(self.svc_frame, bg=CARD)
            r.pack(fill="x", pady=1)
            tk.Label(r, text="●", fg=color, bg=CARD, font=("Segoe UI", 10)).pack(side="left")
            tk.Label(r, text=name, fg=TEXT, bg=CARD, font=("Segoe UI", 10)).pack(side="left", padx=6)
            tk.Label(r, text=detail, fg=MUTED, bg=CARD, font=("Segoe UI", 9)).pack(side="right")

    # ------------------------------------------------------------------ actions
    def _bg(self, fn) -> None:
        if self.busy:
            return
        self.busy = True
        self._set_buttons()

        def run():
            try:
                fn()
            except Exception as e:  # surface, never crash the launcher
                self.ui(lambda e=e: messagebox.showerror("JobHunter", str(e)))
            finally:
                self.busy = False
                self._poll()

        threading.Thread(target=run, daemon=True).start()

    def start(self) -> None:
        def go():
            if call("GET", "/api/health") is None:
                self._spawn_backend()
            if call("POST", "/api/system/start", timeout=15) is None:
                raise RuntimeError("Backend started but engine did not respond. See data/logs/server.log")
            self.open_dashboard()
        self._bg(go)

    def _spawn_backend(self) -> None:
        if not PY.exists():
            raise RuntimeError(f"Backend environment missing: {PY}\nRun scripts/setup.ps1 first.")
        (DATA / "logs").mkdir(parents=True, exist_ok=True)
        log = open(DATA / "logs" / "server.log", "ab")
        self.proc = subprocess.Popen(
            [str(PY), "-m", "uvicorn", "app.main:app", "--host", HOST, "--port", str(PORT), "--no-access-log"],
            cwd=str(BACKEND), stdout=log, stderr=log, creationflags=CREATE_NO_WINDOW)
        for _ in range(60):
            if call("GET", "/api/health", timeout=1):
                return
            if self.proc.poll() is not None:
                raise RuntimeError("Backend exited during startup. See data/logs/server.log")
            time.sleep(0.5)
        raise RuntimeError("Backend did not come up within 30 s. See data/logs/server.log")

    def stop(self, then=None) -> None:
        def go():
            call("POST", "/api/system/stop", {"reason": "user"}, timeout=60)  # graceful, waits for checkpoints
            self._shutdown_backend()
            if then:
                self.ui(then)
        self._bg(go)

    def _shutdown_backend(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        elif call("GET", "/api/health") is not None:
            # backend started by an earlier launcher session: stop it via its PID
            subprocess.run(["powershell", "-NoProfile", "-Command",
                            f"Get-NetTCPConnection -LocalAddress {HOST} -LocalPort {PORT} -State Listen "
                            "-ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess }"],
                           creationflags=CREATE_NO_WINDOW, timeout=20)
        self.proc = None

    def backup(self) -> None:
        def go():
            r = call("POST", "/api/system/backup", timeout=600)
            if r is None:
                raise RuntimeError("Backup failed - START JobHunter first (the backup is made by the running backend).")
            mb = r["size"] / 1_048_576
            self.ui(lambda: messagebox.showinfo("JobHunter", f"Backup saved ({mb:.1f} MB, {r['files']} files):\n{r['path']}\n\n"
                                                             "API keys, the Gmail connection and marketplace sign-ins are "
                                                             "not included."))
        self._bg(go)

    def open_dashboard(self) -> None:
        tok = token()
        webbrowser.open(f"{BASE}/overview" + (f"?session={tok}" if tok else ""))

    def on_close(self) -> None:
        h = call("GET", "/api/health", timeout=1)
        if h is None:
            self.root.destroy()
            return
        if messagebox.askyesno("JobHunter", "JobHunter is running. Stop it and exit?"):
            self.stop(then=self.root.destroy)

    # ------------------------------------------------------------------ status
    def _set_buttons(self, up: bool | None = None, state: str = "stopped") -> None:
        running = state in ("running", "stopping")
        self.start_btn.config(state="disabled" if self.busy or running else "normal")
        self.stop_btn.config(state="disabled" if self.busy or not (up or running) else "normal")
        self.open_btn.config(state="normal" if up else "disabled")

    def _poll(self) -> None:
        def poll():
            st = call("GET", "/api/system/status", timeout=4)
            acts = call("GET", "/api/activity?limit=12", timeout=3) if st else None
            self.ui(lambda: self._render(st, acts))
        threading.Thread(target=poll, daemon=True).start()

    def refresh(self) -> None:
        self._poll()
        self.root.after(2500, self.refresh)

    def _render(self, st: dict | None, acts: list | None) -> None:
        up = st is not None
        state = st["engine"]["state"] if up else "offline"
        color = {"running": GREEN, "stopping": AMBER, "stopped": GREY}.get(state, GREY)
        label = {"running": "RUNNING", "stopping": "STOPPING (finishing work)", "stopped": "BACKEND ON · ENGINE STOPPED",
                 "offline": "STOPPED"}[state]
        if self.busy:
            label, color = "WORKING…", AMBER
        if up and state == "running":
            n = len(st["engine"]["running_tasks"])
            label += f" · {n} task{'s' if n != 1 else ''} active" if n else " · idle"
        self.state_lbl.config(text=f"●  {label}", fg=color)
        self._set_buttons(up, state)

        rows = [("Backend server", GREEN if up else GREY, f"{HOST}:{PORT}" if up else "not running")]
        if up:
            names = {"database": "Database", "n8n": "n8n (Docker)", "ollama": "Ollama (local AI)",
                     "anthropic": "Claude API", "gemini": "Gemini API", "gmail": "Gmail"}
            for k, v in st["services"].items():
                c = GREEN if v.get("ok") else (GREY if v.get("optional") else RED)
                d = "ok" if v.get("ok") else ("not configured" if v.get("configured") is False else v.get("note") or v.get("error") or "offline")
                rows.append((names.get(k, k), c, d))
        self._svc_rows(rows)

        self.activity.config(state="normal")
        self.activity.delete("1.0", "end")
        for a in reversed(acts or []):
            self.activity.insert("end", a["ts"][11:19] + " ", "ts")
            self.activity.insert("end", f"[{a['source']}] {a['message']}\n", a["level"])
        if not acts:
            self.activity.insert("end", "Press START JOBHUNTER to begin." if not up else "No activity yet.")
        self.activity.config(state="disabled")

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    ControlCenter().run()
