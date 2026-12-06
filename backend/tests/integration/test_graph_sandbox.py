"""The whole graph with the real sandbox database. Run: python -m pytest -m db"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "graph"))
from conftest import CATEGORIES, fake_llm, sample  # noqa: E402

from app.config import Settings, get_settings  # noqa: E402
from app.graph.deps import GraphDeps  # noqa: E402
from app.graph.runner import RunService  # noqa: E402
from app.models.reports import DecisionType, ReviewDecision  # noqa: E402
from app.models.state import RunStatus  # noqa: E402

pytestmark = pytest.mark.db


@pytest.fixture
def service(tmp_path):
    base = get_settings()
    settings = base.model_copy(
        update={"app_db_path": tmp_path / "app.sqlite", "runs_dir": tmp_path / "runs"}
    )
    assert isinstance(settings, Settings)

    def make(email_id):
        deps = GraphDeps(
            client=fake_llm(email_id),
            categories=CATEGORIES,
            settings=settings,
            runs_dir=settings.runs_dir,
        )
        return RunService(deps)

    services = []

    def factory(email_id):
        services.append(make(email_id))
        return services[-1]

    yield factory
    for item in services:
        item.close()


@pytest.mark.parametrize("email_id", ["E01", "E02", "E04", "E05"])
def test_email_to_approved_package_with_the_real_sandbox(service, email_id, tmp_path):
    svc = service(email_id)
    name, data = sample(email_id)

    state = svc.start_file(data, name, run_id=f"run-{email_id}")

    assert state.status is RunStatus.AWAITING_REVIEW and state.can_approve
    assert state.sandbox_report.passed and state.sandbox_report.actual_rows == len(
        state.extraction.records
    )
    done = svc.resume(state.run_id, ReviewDecision(decision=DecisionType.APPROVE, reviewer="Pat"))
    assert done.status is RunStatus.APPROVED
    assert (tmp_path / "runs" / state.run_id / "package" / f"{state.run_id}.sql").exists()


def test_an_edit_that_misses_the_row_fails_the_real_sandbox_trial(service):
    svc = service("E01")
    name, data = sample("E01")
    svc.start_file(data, name, run_id="run-e")

    state = svc.resume(
        "run-e",
        ReviewDecision(
            decision=DecisionType.EDIT,
            reviewer="Pat",
            edits=[{"record": 0, "field": "merchant_id", "value": "MRC-000099"}],
        ),
    )

    assert state.sandbox_report is not None and not state.sandbox_report.passed
    assert not state.can_approve
    refused = svc.resume("run-e", ReviewDecision(decision=DecisionType.APPROVE, reviewer="Pat"))
    assert refused.status is RunStatus.AWAITING_REVIEW
