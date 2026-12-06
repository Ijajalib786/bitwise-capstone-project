"""The whole flow over HTTP with the real sandbox database. Run: python -m pytest -m db"""

import pytest
from fastapi.testclient import TestClient
from support import CATEGORIES, InlineExecutor, fake_llm, sample

from app.api.service import ApiService
from app.audit.store import AuditStore
from app.config import get_settings
from app.graph.deps import GraphDeps
from app.graph.runner import RunService
from app.main import create_app
from app.notify.teams import Notifier
from app.observability.langfuse_utils import Tracer

pytestmark = pytest.mark.db


@pytest.fixture
def client(tmp_path):
    settings = get_settings().model_copy(
        update={"app_db_path": tmp_path / "app.sqlite", "runs_dir": tmp_path / "runs"}
    )
    store = AuditStore(settings.app_db_path)
    deps = GraphDeps(
        client=fake_llm("E02"),
        categories=CATEGORIES,
        settings=settings,
        runs_dir=settings.runs_dir,
        listener=lambda run_id, event: store.add_event(run_id, event),
    )
    service = ApiService(
        runs=RunService(deps),
        store=store,
        notifier=Notifier(),
        tracer=Tracer(),
        settings=settings,
        executor=InlineExecutor(),
        llm_ready=lambda: True,
    )
    yield TestClient(create_app(service))
    service.runs.close()


def test_email_to_package_over_http_with_the_real_sandbox(client):
    name, data = sample("E02")
    created = client.post("/api/requests", files={"file": (name, data, "message/rfc822")})
    assert created.status_code == 202
    run_id = created.json()["run_id"]

    detail = client.get(f"/api/requests/{run_id}").json()
    assert detail["status"] == "awaiting_review" and detail["can_approve"]
    assert detail["sandbox_report"]["passed"] and detail["sql"].rstrip().endswith("ROLLBACK;")

    assert client.get(f"/api/requests/{run_id}/package").status_code == 404
    approved = client.post(
        f"/api/requests/{run_id}/review", json={"decision": "approve", "reviewer": "Pat"}
    )
    assert approved.status_code == 200 and approved.json()["status"] == "approved"

    assert client.get(f"/api/requests/{run_id}/package").status_code == 200
    assert "ROLLBACK" in client.get(f"/api/requests/{run_id}/package/sql").text
    stream = client.get(f"/api/requests/{run_id}/events?follow=false")
    assert stream.status_code == 200 and "sandbox_test" in stream.text
