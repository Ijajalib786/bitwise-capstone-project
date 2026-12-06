"""Wiring: build the service once at startup, hand it to the endpoints."""

import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import Request

from app.api.service import ApiService
from app.audit.store import AuditStore
from app.categories.loader import load_categories
from app.config import Settings
from app.graph.deps import GraphDeps
from app.graph.runner import RunService
from app.llm.client import AnthropicClient, ToolResult
from app.notify.teams import make_notifier
from app.observability.langfuse_utils import make_tracer

WORKERS = 4


class LazyClient:
    """Builds the Claude client when it is first needed, so the API starts without a key."""

    def __init__(self, settings: Settings):
        self._settings = settings
        self._client: AnthropicClient | None = None
        self._lock = threading.Lock()
        self.model = settings.anthropic_model

    def call_tool(self, **kwargs: Any) -> ToolResult:
        with self._lock:
            if self._client is None:
                self._client = AnthropicClient.from_settings(self._settings)
        return self._client.call_tool(**kwargs)


def build_service(settings: Settings) -> ApiService:
    store = AuditStore(settings.app_db_path)
    store.mark_interrupted()  # runs cut off by the last shutdown
    tracer = make_tracer(settings)
    deps = GraphDeps(
        client=tracer.wrap_client(LazyClient(settings)),
        categories=load_categories(),
        settings=settings,
        runs_dir=settings.runs_dir,
        threshold=settings.confidence_threshold,
        listener=lambda run_id, event: store.add_event(run_id, event),
        tracer=tracer,
    )
    return ApiService(
        runs=RunService(deps),
        store=store,
        notifier=make_notifier(
            settings.teams_webhook_url.get_secret_value(), settings.app_base_url
        ),
        tracer=tracer,
        settings=settings,
        executor=ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="run"),
        llm_ready=lambda: bool(settings.anthropic_api_key.get_secret_value().strip()),
    )


def close_service(service: ApiService) -> None:
    service.executor.shutdown(wait=True, cancel_futures=True)
    service.tracer.shutdown()
    service.runs.close()


def get_service(request: Request) -> ApiService:
    return request.app.state.service
