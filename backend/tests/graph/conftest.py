"""Fixtures for the graph tests."""

import pytest
from support import CATEGORIES, offline_prepare

from app.config import Settings
from app.graph.deps import GraphDeps
from app.graph.runner import RunService


@pytest.fixture
def make_service(tmp_path):
    services = []

    def make(llm, *, prepare=offline_prepare, **options) -> RunService:
        settings = Settings(
            app_db_path=tmp_path / "app.sqlite", runs_dir=tmp_path / "runs", _env_file=None
        )
        deps = GraphDeps(
            client=llm,
            categories=CATEGORIES,
            settings=settings,
            runs_dir=settings.runs_dir,
            prepare=prepare,
            **options,
        )
        service = RunService(deps)
        services.append(service)
        return service

    yield make
    for service in services:
        service.close()
