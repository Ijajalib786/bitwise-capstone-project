"""The evaluation runner's behaviour when Claude fails. Uses a fake Claude: no network."""

import pytest

from app.config import get_settings
from app.llm import eval as runner
from app.llm.errors import LLMRequestRejected, LLMUnavailable
from app.llm.fake import FakeLLM
from app.llm.schemas import CLASSIFY_TOOL


@pytest.fixture
def tmp_runs(monkeypatch, tmp_path):
    monkeypatch.setenv("RUNS_DIR", str(tmp_path / "runs"))
    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


def use(monkeypatch, fake: FakeLLM) -> FakeLLM:
    monkeypatch.setattr(runner.AnthropicClient, "from_settings", lambda *a, **k: fake)
    return fake


def test_a_rejected_request_stops_the_run_at_once(monkeypatch, tmp_runs):
    fake = use(monkeypatch, FakeLLM({CLASSIFY_TOOL: [LLMRequestRejected("no such model")]}))

    with pytest.raises(LLMRequestRejected, match="no such model"):
        runner.live_run(runner.load_expected([]), 3, "m", None, None)

    assert len(fake.calls) == 1  # not 15 identical failures


def test_main_reports_a_rejected_request_and_exits_with_an_error(monkeypatch, tmp_runs, capsys):
    use(monkeypatch, FakeLLM({CLASSIFY_TOOL: [LLMRequestRejected("no such model")]}))
    monkeypatch.setattr("sys.argv", ["eval", "--live", "--repeat", "1", "--only", "E01"])

    code = runner.main()

    assert code == 2 and "Stopped: no such model" in capsys.readouterr().out


def test_runs_that_all_fail_are_never_reported_as_a_pass(monkeypatch, tmp_runs, capsys):
    use(monkeypatch, FakeLLM({CLASSIFY_TOOL: [LLMUnavailable("busy")] * 4}))

    code = runner.live_run(runner.load_expected(["E01", "E02"]), 2, "m", None, None)

    out = capsys.readouterr().out
    assert code == 1
    assert "ERROR  busy" in out and "errors: 4" in out
    assert "meets_exit_criteria: False" in out and "meets_exit_criteria: True" not in out


def test_the_dry_run_needs_no_key_and_makes_no_call(monkeypatch, tmp_runs, capsys):
    monkeypatch.setattr(
        runner.AnthropicClient,
        "from_settings",
        lambda *a, **k: pytest.fail("a dry run must not create a client"),
    )

    assert runner.dry_run(runner.load_expected(["E01"]), 1) == 0
    assert "No network was used" in capsys.readouterr().out


def test_live_and_dry_run_must_be_chosen_explicitly(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["eval"])

    with pytest.raises(SystemExit) as raised:
        runner.main()

    assert raised.value.code == 2
