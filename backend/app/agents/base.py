"""Agent contract.

Every agent declares: a responsibility, a typed input, a typed output, an
output validation procedure, and how it handles errors. Agents run inside the
orchestrator (never directly from HTTP handlers) so START/STOP, retries,
idempotency and audit apply uniformly.
"""
from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar

from pydantic import BaseModel

from app.core.logs import activity
from app.db import session_scope
from app.models import Task


class AgentStopped(Exception):
    """Raised by an agent when STOP was requested; task becomes 'interrupted'."""


class PermanentError(Exception):
    """An error that retrying cannot fix (bad input, missing config)."""


@dataclass
class AgentContext:
    task_id: int
    stop_event: threading.Event
    checkpoint: dict[str, Any] = field(default_factory=dict)

    def log(self, msg: str, *, agent: str, level: str = "info", data: dict | None = None) -> None:
        activity(msg, source=agent, level=level, data=data, task_id=self.task_id)

    def save_checkpoint(self, **values: Any) -> None:
        """Persist progress so an interrupted task resumes instead of redoing work."""
        self.checkpoint.update(values)
        with session_scope() as s:
            t = s.get(Task, self.task_id)
            if t:
                t.checkpoint = dict(self.checkpoint)

    def should_stop(self) -> bool:
        return self.stop_event.is_set()

    def raise_if_stopping(self) -> None:
        if self.stop_event.is_set():
            raise AgentStopped()


class Agent(ABC):
    name: ClassVar[str]
    title: ClassVar[str]
    responsibility: ClassVar[str]
    phase: ClassVar[int]
    implemented: ClassVar[bool] = True
    input_model: ClassVar[type[BaseModel]]
    output_model: ClassVar[type[BaseModel]]
    # If True, the agent performs an external action that requires an explicit
    # user approval record before it may run (submit application, send email).
    requires_approval: ClassVar[bool] = False
    # Agents sharing an exclusive group never run at the same time (shared sources / tables).
    exclusive_group: ClassVar[str | None] = None

    def parse_input(self, payload: dict[str, Any]) -> BaseModel:
        try:
            return self.input_model.model_validate(payload)
        except Exception as e:  # pydantic.ValidationError
            raise PermanentError(f"invalid input for {self.name}: {e}") from e

    @abstractmethod
    def run(self, ctx: AgentContext, inp: BaseModel) -> BaseModel: ...

    def validate_output(self, out: BaseModel) -> list[str]:
        """Return a list of problems; empty means the output is acceptable."""
        return []

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "responsibility": self.responsibility,
            "phase": self.phase,
            "implemented": self.implemented,
            "requires_approval": self.requires_approval,
            "input_schema": self.input_model.model_json_schema() if self.implemented else None,
        }


class _Empty(BaseModel):
    pass


class PlannedAgent(Agent):
    """Placeholder for an agent scheduled in a later phase. Refuses to run."""

    implemented = False
    input_model = _Empty
    output_model = _Empty

    def run(self, ctx: AgentContext, inp: BaseModel) -> BaseModel:
        raise PermanentError(f"agent '{self.name}' is not implemented yet (phase {self.phase})")
