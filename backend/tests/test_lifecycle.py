"""START/STOP lifecycle, idempotency, graceful stop with checkpoint, crash recovery."""
import time

from pydantic import BaseModel

from app.agents.base import Agent, AgentContext
from app.agents.registry import register_agent
from app.core.engine import Engine
from app.db import session_scope
from app.models import SystemRun, Task
from tests.conftest import wait_for


class _In(BaseModel):
    steps: int = 30


class _Out(BaseModel):
    done_steps: int
    resumed_from: int


class SlowAgent(Agent):
    name = "test_slow"
    title = "Slow test agent"
    responsibility = "test"
    phase = 0
    input_model = _In
    output_model = _Out

    def run(self, ctx: AgentContext, inp: _In) -> _Out:
        start = int(ctx.checkpoint.get("step", 0))
        for i in range(start, inp.steps):
            ctx.raise_if_stopping()
            time.sleep(0.05)
            ctx.save_checkpoint(step=i + 1)
        return _Out(done_steps=inp.steps, resumed_from=start)


register_agent(SlowAgent())


def _task(tid):
    with session_scope() as s:
        t = s.get(Task, tid)
        return {"status": t.status, "checkpoint": t.checkpoint, "result": t.result, "error": t.error}


def test_start_stop_and_status(client, engine_stopped):
    assert client.get("/api/system/status").json()["engine"]["state"] == "stopped"
    r = client.post("/api/system/start").json()
    assert r["state"] == "running" and r["run_id"]
    # starting twice is a no-op, same run
    assert client.post("/api/system/start").json()["run_id"] == r["run_id"]
    # the health task queued by START completes
    wait_for(lambda: any(t["agent"] == "system_health" and t["status"] == "completed"
                         for t in client.get("/api/tasks").json()))
    s = client.post("/api/system/stop", json={"reason": "user"}).json()
    assert s["state"] == "stopped"
    runs = client.get("/api/system/runs").json()
    assert runs[0]["id"] == r["run_id"] and runs[0]["status"] == "stopped" and runs[0]["stopped_at"]


def test_no_processing_while_stopped(client, engine_stopped):
    tid, created = Engine.enqueue("system_health", {}, idempotency_key="health:stopped-test")
    assert created
    time.sleep(0.4)
    assert _task(tid)["status"] == "queued"  # nothing runs until START
    client.post("/api/system/start")
    wait_for(lambda: _task(tid)["status"] == "completed")


def test_idempotency_key_prevents_duplicates(client):
    a, c1 = Engine.enqueue("system_health", {}, idempotency_key="dup-key-1")
    b, c2 = Engine.enqueue("system_health", {}, idempotency_key="dup-key-1")
    assert a == b and c1 and not c2


def test_graceful_stop_checkpoints_and_resumes(client, engine_stopped):
    tid, _ = Engine.enqueue("test_slow", {"steps": 40}, idempotency_key="slow-1")
    client.post("/api/system/start")
    wait_for(lambda: (_task(tid)["checkpoint"] or {}).get("step", 0) >= 3)
    client.post("/api/system/stop", json={"reason": "user"})
    t = _task(tid)
    assert t["status"] == "interrupted", t
    step_at_stop = t["checkpoint"]["step"]
    assert 0 < step_at_stop < 40
    # restart: recovered and resumed from the checkpoint, not from zero
    client.post("/api/system/start")
    wait_for(lambda: _task(tid)["status"] == "completed", timeout=15)
    res = _task(tid)["result"]
    assert res["done_steps"] == 40 and res["resumed_from"] >= step_at_stop


def test_crash_recovery(client, engine_stopped):
    # simulate a power-off: a run left 'running' with an orphaned running task
    with session_scope() as s:
        run = SystemRun(status="running")
        s.add(run)
        s.flush()
        t = Task(agent="system_health", status="running", attempts=1, run_id=run.id,
                 idempotency_key="orphan-1")
        s.add(t)
        s.flush()
        run_id, tid = run.id, t.id
    client.post("/api/system/start")
    with session_scope() as s:
        assert s.get(SystemRun, run_id).status == "crashed"
    wait_for(lambda: _task(tid)["status"] == "completed")


def test_unknown_agent_rejected():
    import pytest

    with pytest.raises(KeyError):
        Engine.enqueue("no_such_agent", {})


def test_planned_agent_fails_permanently(client, engine_stopped):
    from app.agents.registry import _planned, register_agent
    register_agent(_planned("test_planned", "Planned test agent", 99, "placeholder"))
    tid, _ = Engine.enqueue("test_planned", {}, idempotency_key="planned-1", max_attempts=1)
    client.post("/api/system/start")
    wait_for(lambda: _task(tid)["status"] == "failed")
    assert "not implemented" in _task(tid)["error"]
