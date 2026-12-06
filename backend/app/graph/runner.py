"""Start a run, resume it with the reviewer's decision, read its state. The API (Phase 6) and
the developer tool both go through here."""

import json
import re
import sqlite3
import uuid
from collections.abc import Sequence
from typing import Any

from langgraph.types import Command

from app.graph.builder import build_graph, open_checkpointer
from app.graph.deps import GraphDeps
from app.graph.nodes.parse_email import PASTED_FILE, SOURCE_FILE
from app.models.reports import ReviewDecision
from app.models.state import RequestState, RunStatus

_RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
TERMINAL = {RunStatus.APPROVED, RunStatus.REJECTED, RunStatus.CLARIFICATION_SENT, RunStatus.FAILED}


class RunError(Exception):
    """A request the runner cannot honour. The message is safe to show."""


class RunService:
    def __init__(self, deps: GraphDeps):
        self.deps = deps
        saver, self._conn = open_checkpointer(deps.settings.app_db_path)
        self._graph = build_graph(deps, saver)

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _config(run_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": run_id}}

    def _new_run_id(self, run_id: str | None) -> str:
        run_id = run_id or f"run-{uuid.uuid4().hex[:12]}"
        if not _RUN_ID.fullmatch(run_id):
            raise RunError("The run ID is not in a safe format.")
        if self.deps.run_dir(run_id).exists():
            raise RunError("A run with this ID already exists.")
        return run_id

    def create_file(
        self,
        data: bytes,
        filename: str | None = None,
        *,
        run_id: str | None = None,
        category_override: str | None = None,
    ) -> RequestState:
        """Save the submitted file and return the new run. Nothing is executed yet."""
        run_id = self._new_run_id(run_id)
        folder = self.deps.run_dir(run_id) / "source"
        folder.mkdir(parents=True)
        (self.deps.run_dir(run_id) / SOURCE_FILE).write_bytes(data)
        state = RequestState(
            run_id=run_id,
            source_kind="file",
            source_name=(filename or None) and filename[:200],
            category_override=category_override,
        )
        return state

    def start_file(self, data: bytes, filename: str | None = None, **options: Any) -> RequestState:
        return self.execute(self.create_file(data, filename, **options))

    def create_pasted(
        self,
        text: str,
        images: Sequence[tuple[str, bytes]] = (),
        *,
        run_id: str | None = None,
        category_override: str | None = None,
    ) -> RequestState:
        """Save pasted text and images and return the new run. Nothing is executed yet."""
        run_id = self._new_run_id(run_id)
        run_dir = self.deps.run_dir(run_id)
        (run_dir / "source").mkdir(parents=True)
        for i, (_, content) in enumerate(images, start=1):
            (run_dir / "source" / f"image_{i:03d}.bin").write_bytes(content)
        meta = {"text": text, "image_names": [name for name, _ in images]}
        (run_dir / PASTED_FILE).write_text(json.dumps(meta), encoding="utf-8")
        state = RequestState(
            run_id=run_id, source_kind="pasted", category_override=category_override
        )
        return state

    def start_pasted(
        self, text: str, images: Sequence[tuple[str, bytes]] = (), **options: Any
    ) -> RequestState:
        return self.execute(self.create_pasted(text, images, **options))

    def execute(self, state: RequestState) -> RequestState:
        """Run a new run up to the review pause (or its end)."""
        self._graph.invoke({"run": state.model_dump(mode="json")}, self._config(state.run_id))
        return self.get_state(state.run_id)

    def get_state(self, run_id: str) -> RequestState:
        snapshot = self._graph.get_state(self._config(run_id))
        if not snapshot.values:
            raise RunError("There is no such run.")
        return RequestState.model_validate(snapshot.values["run"])

    def is_paused(self, run_id: str) -> bool:
        return "human_review" in self._graph.get_state(self._config(run_id)).next

    def pending_review(self, run_id: str) -> dict[str, Any] | None:
        """What the reviewer sees, or None if the run is not waiting for a decision."""
        for task in self._graph.get_state(self._config(run_id)).tasks:
            for pending in task.interrupts:
                return pending.value
        return None

    def resume(self, run_id: str, decision: ReviewDecision | dict[str, Any]) -> RequestState:
        if not _RUN_ID.fullmatch(run_id):
            raise RunError("The run ID is not in a safe format.")
        state = self.get_state(run_id)
        if state.status in TERMINAL or not self.is_paused(run_id):
            raise RunError("This run is not waiting for a decision.")
        payload = (
            decision.model_dump(mode="json") if isinstance(decision, ReviewDecision) else decision
        )
        self._graph.invoke(Command(resume=payload), self._config(run_id))
        return self.get_state(run_id)


__all__ = ["RunError", "RunService", "sqlite3"]
