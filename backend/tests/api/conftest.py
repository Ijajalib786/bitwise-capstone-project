"""Fixtures for the API tests: the real endpoints, fake Claude, no network."""

import pytest
from fastapi.testclient import TestClient
from support import CATEGORIES, InlineExecutor, offline_prepare

from app.api.service import ApiService
from app.audit.store import AuditStore
from app.config import Settings
from app.graph.deps import GraphDeps
from app.graph.runner import RunService
from app.main import create_app
from app.notify.teams import Notifier
from app.observability.langfuse_utils import Tracer


class Api:
    def __init__(self, client: TestClient, service: ApiService, store: AuditStore, tmp_path):
        self.client, self.service, self.store, self.tmp_path = client, service, store, tmp_path

    def post_file(self, data: bytes, name: str, **form):
        return self.client.post(
            "/api/requests", files={"file": (name, data, "message/rfc822")}, data=form
        )

    def decide(self, run_id: str, kind: str, **extra):
        body = {"decision": kind, "reviewer": "Pat", **extra}
        return self.client.post(f"/api/requests/{run_id}/review", json=body)


@pytest.fixture
def make_api(tmp_path):
    made = []

    def make(llm, *, prepare=offline_prepare, notifier=None, tracer=None, llm_ready=True, **opts):
        settings = Settings(
            app_db_path=tmp_path / "app.sqlite", runs_dir=tmp_path / "runs", _env_file=None, **opts
        )
        store = AuditStore(settings.app_db_path)
        tracer = tracer or Tracer()
        deps = GraphDeps(
            client=llm,
            categories=CATEGORIES,
            settings=settings,
            runs_dir=settings.runs_dir,
            prepare=prepare,
            listener=lambda run_id, event: store.add_event(run_id, event),
            tracer=tracer,
        )
        service = ApiService(
            runs=RunService(deps),
            store=store,
            notifier=notifier or Notifier(),
            tracer=tracer,
            settings=settings,
            executor=InlineExecutor(),
            llm_ready=lambda: llm_ready,
        )
        made.append(service)
        return Api(TestClient(create_app(service)), service, store, tmp_path)

    yield make
    for service in made:
        service.runs.close()
