"""Everything the endpoints do, in one place: start runs, record decisions, answer questions.

The graph does the work and holds the rules. This layer repeats the approval guard before it
resumes anything (so a refused decision is answered at once and recorded), keeps the audit
record, and triggers notifications and traces. Nothing here puts SQL or email text into an
event or a notification.
"""

import io
import logging
import re
import threading
import zipfile
from collections.abc import Callable, Sequence
from concurrent.futures import Executor
from pathlib import Path
from typing import Any

from app.audit.store import AuditStore
from app.config import Settings
from app.graph.nodes.human_review import refusal
from app.graph.nodes.prepare_review import blocked_reason
from app.graph.runner import TERMINAL, RunError, RunService
from app.models.reports import DecisionType, ReviewDecision, utc_now
from app.models.state import RequestState, RunStatus
from app.notify.teams import Notifier
from app.observability.langfuse_utils import Tracer

log = logging.getLogger("scriptsmith.api")

RUN_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAX_TEXT_CHARS = 200_000
MAX_NAME_CHARS = 200
THRESHOLD_KEY = "confidence_threshold"
TEAMS_KEY = "teams_enabled"

_NOTIFY = {
    RunStatus.AWAITING_REVIEW: "review_pending",
    RunStatus.APPROVED: "approved",
    RunStatus.REJECTED: "rejected",
    RunStatus.CLARIFICATION_SENT: "clarification_drafted",
}


class ApiError(Exception):
    """An answer for the client. The message is fixed text, safe to show."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class ApiService:
    def __init__(
        self,
        *,
        runs: RunService,
        store: AuditStore,
        notifier: Notifier,
        tracer: Tracer,
        settings: Settings,
        executor: Executor,
        llm_ready: Callable[[], bool],
    ):
        self.runs = runs
        self.store = store
        self.notifier = notifier
        self.tracer = tracer
        self.settings = settings
        self.executor = executor
        self.llm_ready = llm_ready
        self._busy: set[str] = set()
        self._guard = threading.Lock()
        saved = store.get_setting(THRESHOLD_KEY)
        if saved is not None:
            runs.deps.threshold = float(saved)

    # --- helpers ----------------------------------------------------------------------------

    @staticmethod
    def check_id(run_id: str) -> str:
        if not RUN_ID.fullmatch(run_id):
            raise ApiError(404, "There is no such run.")
        return run_id

    def _row(self, run_id: str) -> dict[str, Any]:
        row = self.store.get_request(self.check_id(run_id))
        if row is None:
            raise ApiError(404, "There is no such run.")
        return row

    def _claim(self, run_id: str) -> None:
        with self._guard:
            if run_id in self._busy:
                raise ApiError(409, "This run is being processed. Try again in a moment.")
            self._busy.add(run_id)

    def _release(self, run_id: str) -> None:
        with self._guard:
            self._busy.discard(run_id)

    def _check_category(self, category: str | None) -> str | None:
        if category in (None, ""):
            return None
        if category != "unknown" and category not in self.runs.deps.categories:
            raise ApiError(422, "That request type is not supported.")
        return category

    def _require_llm(self) -> None:
        if not self.llm_ready():
            raise ApiError(503, "Claude is not configured. Add ANTHROPIC_API_KEY to config/.env.")

    # --- starting a run ----------------------------------------------------------------------

    def submit_file(self, data: bytes, filename: str | None, category: str | None) -> str:
        category = self._check_category(category)
        self._require_llm()
        name = (filename or "")[:MAX_NAME_CHARS] or None
        try:
            state = self.runs.create_file(data, name, category_override=category)
        except RunError as error:
            raise ApiError(400, str(error)) from error
        return self._queue(state, name)

    def submit_pasted(
        self, text: str, images: Sequence[tuple[str, bytes]], category: str | None
    ) -> str:
        category = self._check_category(category)
        self._require_llm()
        if len(text) > MAX_TEXT_CHARS:
            raise ApiError(413, "The text is too long.")
        try:
            state = self.runs.create_pasted(text, images, category_override=category)
        except RunError as error:
            raise ApiError(400, str(error)) from error
        return self._queue(state, None)

    def _queue(self, state: RequestState, source_name: str | None) -> str:
        self.store.create_request(state.run_id, source_name)
        self._claim(state.run_id)
        self.executor.submit(self._execute, state)
        return state.run_id

    def _execute(self, state: RequestState) -> None:
        run_id = state.run_id
        try:
            self.store.set_status(run_id, RunStatus.PROCESSING)
            result = self.runs.execute(state)
            self._finish(result, RunStatus.RECEIVED.value)
        except Exception as error:  # the graph catches its own errors; this is the last net
            log.error("Run %s stopped: %s", run_id, type(error).__name__)
            self.store.set_status(run_id, RunStatus.FAILED, "The run could not be completed.")
        finally:
            self._release(run_id)

    def _finish(self, state: RequestState, previous: str) -> None:
        self.store.sync_from_state(state)
        self.tracer.scores(state)
        kind = _NOTIFY.get(state.status)
        if kind and state.status.value != previous and self._teams_on():
            summary = {
                "run_id": state.run_id,
                "category": state.classification.category if state.classification else None,
                "rows": len(state.extraction.records),
                "flags": len(state.flags),
                "status": state.status.value,
            }
            self.executor.submit(self.notifier.send, kind, summary)

    def _teams_on(self) -> bool:
        return self.notifier.enabled and self.store.get_setting(TEAMS_KEY) != "false"

    # --- reading ----------------------------------------------------------------------------

    def detail(self, run_id: str) -> dict[str, Any]:
        row = self._row(run_id)
        try:
            state = self.runs.get_state(run_id)
        except RunError:  # queued, not yet saved by the graph
            return {"run_id": run_id, "status": row["status"], "queued": True, "request": row}
        paused = state.status is RunStatus.AWAITING_REVIEW and self.runs.is_paused(run_id)
        review = self.runs.pending_review(run_id) if paused else None
        return {
            "run_id": run_id,
            "status": state.status.value,
            "queued": False,
            "request": row,
            "email": state.email.model_dump(mode="json") if state.email else None,
            "images": [
                {"index": i.index, "width": i.width, "height": i.height, "name": i.display_name}
                for i in state.images
            ],
            "skipped": [s.model_dump(mode="json") for s in state.skipped],
            "parse_warnings": state.parse_warnings,
            "classification": state.classification.model_dump(mode="json")
            if state.classification
            else None,
            "extraction": state.extraction.model_dump(mode="json"),
            "flags": state.flags,
            "sql": state.sql,
            "build_problems": state.build_problems,
            "static_report": state.static_report.model_dump(mode="json")
            if state.static_report
            else None,
            "sandbox_report": state.sandbox_report.model_dump(mode="json")
            if state.sandbox_report
            else None,
            "can_approve": paused and state.can_approve,
            "blocked_reason": blocked_reason(state) if paused else None,
            "edits_left": review["edits_left"] if review else None,
            "waiting_for_decision": paused,
            "clarification_draft": state.clarification_draft.model_dump(mode="json")
            if state.clarification_draft
            else None,
            "package_ready": self._package_dir(state) is not None,
            "error": state.error,
            "decisions": self.store.decisions(run_id),
        }

    def list_requests(self, status: str | None, limit: int, offset: int) -> dict[str, Any]:
        if status is not None and status not in {s.value for s in RunStatus}:
            raise ApiError(422, "That status does not exist.")
        rows, total = self.store.list_requests(status, limit, offset)
        return {"total": total, "items": rows}

    def events_after(self, run_id: str, seq: int) -> list[dict[str, Any]]:
        return self.store.events_after(self.check_id(run_id), seq)

    def request_status(self, run_id: str) -> str:
        return self._row(run_id)["status"]

    def image_path(self, run_id: str, number: int) -> Path:
        self._row(run_id)
        try:
            state = self.runs.get_state(run_id)
        except RunError as error:
            raise ApiError(404, "There is no such image.") from error
        root = self.runs.deps.run_dir(run_id).resolve()
        for image in state.images:
            if image.index == number:
                path = (root / image.path).resolve()
                if root in path.parents and path.is_file():
                    return path
        raise ApiError(404, "There is no such image.")

    # --- decisions --------------------------------------------------------------------------

    def review(self, run_id: str, submitted: ReviewDecision) -> dict[str, Any]:
        self._row(run_id)
        # The time is ours: a client-supplied time would make the audit trail unreliable
        decision = submitted.model_copy(update={"timestamp": utc_now()})
        self._claim(run_id)
        try:
            try:
                state = self.runs.get_state(run_id)
            except RunError as error:
                raise ApiError(409, "This run is not waiting for a decision.") from error
            if (
                state.status is not RunStatus.AWAITING_REVIEW
                or state.status in TERMINAL
                or not self.runs.is_paused(run_id)
            ):
                raise ApiError(409, "This run is not waiting for a decision.")
            problem = refusal(state, decision, self.runs.deps)
            if problem:
                self.store.record_decision(run_id, decision, "refused", problem)
                self.tracer.decision(run_id, decision, "refused")
                raise ApiError(409, problem)
            self.store.record_decision(run_id, decision, "accepted")
            self.tracer.decision(run_id, decision, "accepted")
            previous = state.status.value  # an edit that returns to review is not "new"
            self.store.set_status(run_id, RunStatus.PROCESSING)
            try:
                result = self.runs.resume(run_id, decision)
            except Exception as error:
                log.error("Run %s could not resume: %s", run_id, type(error).__name__)
                self.store.set_status(
                    run_id, RunStatus.FAILED, "The decision could not be applied."
                )
                raise ApiError(500, "The decision could not be applied.") from error
            self._finish(result, previous)
        finally:
            self._release(run_id)
        return self.detail(run_id)

    # --- the package ------------------------------------------------------------------------

    def _package_dir(self, state: RequestState) -> Path | None:
        if state.status is not RunStatus.APPROVED or not state.package_path:
            return None
        folder = self.runs.deps.run_dir(state.run_id) / state.package_path
        if (folder / f"{state.run_id}.sql").is_file() and (folder / "report.json").is_file():
            return folder
        return None

    def package(self, run_id: str, part: str) -> tuple[bytes, str, str]:
        """(content, media type, file name) of the zip, the script or the report."""
        self._row(run_id)
        try:
            state = self.runs.get_state(run_id)
        except RunError as error:
            raise ApiError(404, "There is no package for this run.") from error
        folder = self._package_dir(state)
        if folder is None:
            raise ApiError(404, "There is no package for this run.")
        sql_name, report_name = f"{run_id}.sql", "report.json"
        if part == "sql":
            return (folder / sql_name).read_bytes(), "text/plain; charset=utf-8", sql_name
        if part == "report":
            return (folder / report_name).read_bytes(), "application/json", report_name
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.write(folder / sql_name, sql_name)
            archive.write(folder / report_name, report_name)
        return buffer.getvalue(), "application/zip", f"{run_id}.zip"

    # --- templates and configuration -------------------------------------------------------

    def templates(self) -> list[dict[str, Any]]:
        items = []
        for c in self.runs.deps.categories.values():
            from app.sql.builder import TEMPLATES_DIR

            items.append(
                {
                    "name": c.name,
                    "title": c.title,
                    "description": c.description,
                    "target_table": c.target_table,
                    "approved_tables": list(c.approved_tables),
                    "expected_rows": c.expected_rows,
                    "has_sql_template": (TEMPLATES_DIR / c.template).is_file(),
                    "record_fields": [_field(f) for f in c.record_fields],
                    "shared_fields": [_field(f) for f in c.shared_fields],
                }
            )
        return items

    def config(self) -> dict[str, Any]:
        s = self.settings
        return {
            "confidence_threshold": self.runs.deps.threshold,
            "teams": {"configured": self.notifier.enabled, "enabled": self._teams_on()},
            "langfuse": {
                "enabled": self.tracer.enabled,
                "capture_content": s.langfuse_capture_content,
            },
            "claude_configured": self.llm_ready(),
            "model": s.anthropic_model,
            "limits": {"max_upload_mb": s.max_upload_mb, "max_upload_images": s.max_upload_images},
            "folders": {
                "runs": _relative(s.runs_dir),
                "database": _relative(s.app_db_path),
            },  # read only
        }

    def update_config(self, threshold: float | None, teams_enabled: bool | None) -> dict[str, Any]:
        if threshold is not None:
            self.store.set_setting(THRESHOLD_KEY, repr(float(threshold)))
            self.runs.deps.threshold = float(threshold)
        if teams_enabled is not None:
            if teams_enabled and not self.notifier.enabled:
                raise ApiError(409, "No Teams webhook is configured in config/.env.")
            self.store.set_setting(TEAMS_KEY, "true" if teams_enabled else "false")
        return self.config()


def _field(f: Any) -> dict[str, Any]:
    return {
        "name": f.name,
        "type": f.type.value,
        "role": f.role.value,
        "column": f.column,
        "required": f.required,
        "pattern": f.pattern,
        "values": list(f.values) if f.values else None,
    }


def _relative(path: Path) -> str:
    from app.config import REPO_ROOT

    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.name


__all__ = ["ApiError", "ApiService", "DecisionType"]
