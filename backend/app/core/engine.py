"""Central orchestrator + START/STOP lifecycle.

Lifecycle states: stopped -> running -> stopping -> stopped.

* Work only happens while the engine is RUNNING (user clicked START).
* Tasks are durable rows; claiming is atomic (UPDATE ... WHERE status='queued').
* idempotency_key makes enqueueing the same logical work twice a no-op, so a
  restart never processes something twice.
* STOP: no new tasks are claimed, agents get a cooperative stop signal, the
  engine waits up to ``graceful_stop_timeout_s`` and records anything still in
  flight as 'interrupted' (with its checkpoint) so it resumes on next START.
* Crash/shutdown recovery: on START, a previous run left 'running' is marked
  'crashed' and its orphaned tasks are re-queued.
"""
from __future__ import annotations

import asyncio
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.agents.base import AgentContext, AgentStopped, PermanentError
from app.config import get_settings
from app.core.logs import activity, audit, log
from app.db import session_scope, utcnow
from app.models import SystemRun, Task


class Engine:
    def __init__(self) -> None:
        self.state = "stopped"
        self.run_id: int | None = None
        self.started_at: datetime | None = None
        self._stop_event = threading.Event()
        self._loop_task: asyncio.Task | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._inflight: dict[int, asyncio.Future] = {}
        self._lock = asyncio.Lock()
        self._next_schedule = 0.0

    # ------------------------------------------------------------ queue API
    @staticmethod
    def enqueue(agent: str, payload: dict[str, Any] | None = None, *, idempotency_key: str | None = None,
                priority: int = 100, max_attempts: int = 3, db=None) -> tuple[int, bool]:
        """Queue work. Returns (task_id, created). Existing key -> existing task.

        Pass ``db`` to enqueue inside the caller's transaction (atomic with it).
        """
        from app.agents.registry import get_agent

        get_agent(agent)  # raises KeyError for unknown agents
        if db is not None:
            return Engine._enqueue(db, agent, payload, idempotency_key, priority, max_attempts)
        with session_scope() as s:
            return Engine._enqueue(s, agent, payload, idempotency_key, priority, max_attempts)

    @staticmethod
    def _enqueue(s, agent, payload, idempotency_key, priority, max_attempts) -> tuple[int, bool]:
        if idempotency_key:
            existing = s.scalar(select(Task).where(Task.idempotency_key == idempotency_key))
            if existing:
                return existing.id, False
        t = Task(agent=agent, payload=payload or {}, idempotency_key=idempotency_key,
                 priority=priority, max_attempts=max_attempts)
        try:
            with s.begin_nested():  # savepoint: a key collision rolls back only this insert
                s.add(t)
                s.flush()
        except IntegrityError:  # raced with another enqueue of the same key
            existing = s.scalar(select(Task).where(Task.idempotency_key == idempotency_key))
            assert existing
            return existing.id, False
        return t.id, True

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> dict[str, Any]:
        async with self._lock:
            if self.state in ("running", "stopping"):
                return self.status()
            recovered = self._recover()
            with session_scope() as s:
                run = SystemRun()
                s.add(run)
                s.flush()
                self.run_id = run.id
            self.started_at = utcnow()
            self._stop_event = threading.Event()
            s_ = get_settings()
            self._executor = ThreadPoolExecutor(max_workers=s_.worker_concurrency, thread_name_prefix="agent")
            self.state = "running"
            self._loop_task = asyncio.create_task(self._loop())
            activity("JobHunter STARTED", data={"run_id": self.run_id, "recovered_tasks": recovered})
            audit("user", "engine.start", f"run:{self.run_id}")
            return self.status()

    async def stop(self, reason: str = "user") -> dict[str, Any]:
        async with self._lock:
            if self.state != "running":
                return self.status()
            self.state = "stopping"
            activity("STOP requested - finishing in-flight work, no new tasks", data={"reason": reason})
            self._stop_event.set()
            if self._loop_task:
                self._loop_task.cancel()
                try:
                    await self._loop_task
                except asyncio.CancelledError:
                    pass
            pending = list(self._inflight.values())
            if pending:
                await asyncio.wait(pending, timeout=get_settings().graceful_stop_timeout_s)
            # anything still running is recorded, never abandoned silently
            with session_scope() as s:
                for tid in list(self._inflight):
                    t = s.get(Task, tid)
                    if t and t.status == "running":
                        t.status = "interrupted"
                        t.error = "engine stopped before task finished"
                run = s.get(SystemRun, self.run_id) if self.run_id else None
                if run:
                    run.status, run.stopped_at, run.stop_reason = "stopped", utcnow(), reason
            if self._executor:
                self._executor.shutdown(wait=False, cancel_futures=True)
            self._inflight.clear()
            self.state = "stopped"
            activity("JobHunter STOPPED", data={"run_id": self.run_id, "reason": reason})
            audit("user" if reason == "user" else "system", "engine.stop", f"run:{self.run_id}", {"reason": reason})
            return self.status()

    def _recover(self) -> int:
        """Handle a previous crash / power-off: mark run crashed, requeue orphans."""
        n = 0
        with session_scope() as s:
            for run in s.scalars(select(SystemRun).where(SystemRun.status == "running")):
                run.status, run.stopped_at, run.stop_reason = "crashed", utcnow(), "process ended without STOP"
            for t in s.scalars(select(Task).where(Task.status.in_(["running", "interrupted"]))):
                if t.attempts < t.max_attempts:
                    t.status = "queued"
                    n += 1
                else:
                    t.status = "failed"
                    t.error = (t.error or "") + " | gave up after interruption"
        if n:
            activity(f"Recovered {n} interrupted task(s); they will resume from checkpoint", level="warning")
        return n

    # ------------------------------------------------------------ worker loop
    async def _loop(self) -> None:
        s_ = get_settings()
        loop = asyncio.get_running_loop()
        while self.state == "running":
            try:
                free = s_.worker_concurrency - len(self._inflight)
                for _ in range(max(free, 0)):
                    tid = self._claim_next()
                    if tid is None:
                        break
                    fut = loop.run_in_executor(self._executor, self._execute, tid)
                    self._inflight[tid] = asyncio.ensure_future(fut)
                    self._inflight[tid].add_done_callback(lambda _f, t=tid: self._inflight.pop(t, None))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("orchestrator loop error")
            if time.monotonic() >= self._next_schedule:
                self._next_schedule = time.monotonic() + 60
                try:
                    from app.core.scheduler import tick

                    tick()
                except Exception:
                    log.exception("scheduler error")
            await asyncio.sleep(s_.task_poll_interval_s)

    def _claim_next(self) -> int | None:
        from app.agents.registry import all_agents

        groups = {a.name: a.exclusive_group for a in all_agents() if a.exclusive_group}
        with session_scope() as s:
            running = set(s.scalars(select(Task.agent).where(Task.status == "running", Task.agent.in_(list(groups)))))
            busy_groups = {groups[a] for a in running}
            blocked = [a for a, g in groups.items() if g in busy_groups]
            q = select(Task.id).where(Task.status == "queued")
            if blocked:
                q = q.where(Task.agent.notin_(blocked))
            cand = s.scalar(q.order_by(Task.priority, Task.id).limit(1))
            if cand is None:
                return None
            res = s.execute(update(Task).where(Task.id == cand, Task.status == "queued")
                            .values(status="running", started_at=utcnow(), run_id=self.run_id,
                                    attempts=Task.attempts + 1))
            return cand if res.rowcount == 1 else None

    def _execute(self, task_id: int) -> None:
        from app.agents.registry import get_agent

        with session_scope() as s:
            t = s.get(Task, task_id)
            assert t
            agent_name, payload, checkpoint = t.agent, dict(t.payload or {}), dict(t.checkpoint or {})
            attempts, max_attempts = t.attempts, t.max_attempts
        agent = get_agent(agent_name)
        ctx = AgentContext(task_id=task_id, stop_event=self._stop_event, checkpoint=checkpoint)
        status, result, error = "completed", None, None
        try:
            ctx.log(f"started (attempt {attempts}/{max_attempts})", agent=agent_name)
            inp = agent.parse_input(payload)
            out = agent.run(ctx, inp)
            problems = agent.validate_output(out)
            if problems:
                raise PermanentError("output validation failed: " + "; ".join(problems))
            result = out.model_dump(mode="json")
            ctx.log("completed", agent=agent_name)
        except AgentStopped:
            status, error = "interrupted", "stopped by user; will resume on next START"
            ctx.log("interrupted by STOP (checkpoint saved)", agent=agent_name, level="warning")
        except PermanentError as e:
            status, error = "failed", str(e)
            ctx.log(f"failed: {e}", agent=agent_name, level="error")
        except Exception as e:  # transient -> retry
            error = f"{type(e).__name__}: {e}"
            status = "queued" if attempts < max_attempts and not self._stop_event.is_set() else "failed"
            ctx.log(f"error: {error} -> {'retrying' if status == 'queued' else 'giving up'}",
                    agent=agent_name, level="error", data={"trace": traceback.format_exc()[-1500:]})
        with session_scope() as s:
            t = s.get(Task, task_id)
            assert t
            t.status, t.result, t.error = status, result, error
            if status in ("completed", "failed"):
                t.finished_at = utcnow()

    # ------------------------------------------------------------ status
    def status(self) -> dict[str, Any]:
        running = []
        if self._inflight:
            with session_scope() as s:
                for t in s.scalars(select(Task).where(Task.id.in_(list(self._inflight)))):
                    running.append({"task_id": t.id, "agent": t.agent,
                                    "started_at": t.started_at.isoformat() if t.started_at else None})
        with session_scope() as s:
            from sqlalchemy import func

            counts = dict(s.execute(select(Task.status, func.count()).group_by(Task.status)).all())
        return {
            "state": self.state,
            "run_id": self.run_id,
            "started_at": self.started_at.isoformat() if self.started_at and self.state != "stopped" else None,
            "running_tasks": running,
            "task_counts": counts,
        }


engine = Engine()
