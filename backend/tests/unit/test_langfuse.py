"""Langfuse tracing against a fake client. Nothing leaves this machine."""

from contextlib import contextmanager

import pytest
from support import classification_answer, entry, extraction_answer, fake_llm

from app.config import Settings
from app.llm.errors import LLMUnavailable
from app.llm.fake import FakeLLM
from app.llm.schemas import CLASSIFY_TOOL
from app.models.fields import ExtractedData, FieldValue
from app.models.reports import (
    CheckResult,
    DecisionType,
    FieldEdit,
    ReviewDecision,
    SandboxReport,
    StaticReport,
)
from app.models.state import RequestState
from app.observability.langfuse_utils import (
    LangfuseTracer,
    Tracer,
    make_tracer,
    readable_input,
    trace_id_for,
)


class FakeObservation:
    def __init__(self, record):
        self.record = record

    def update(self, **fields):
        self.record["updates"].append(fields)


class FakeLangfuse:
    def __init__(self, fail=False):
        self.observations, self.scores, self.fail = [], [], fail
        self.flushed = self.closed = False

    @contextmanager
    def _context(self, record):
        self.observations.append(record)
        yield FakeObservation(record)
        record["ended"] = True

    def start_as_current_observation(self, **kwargs):
        if self.fail:
            raise RuntimeError("langfuse is down")
        return self._context({**kwargs, "updates": [], "ended": False})

    def create_score(self, **kwargs):
        if self.fail:
            raise RuntimeError("langfuse is down")
        self.scores.append(kwargs)

    def flush(self):
        self.flushed = True

    def shutdown(self):
        self.closed = True


def state_with_values():
    return RequestState(
        run_id="run-1",
        flags=["a"],
        extraction=ExtractedData(
            shared={"new_status": FieldValue(value="WON", confidence=0.9, source="text")},
            records=[{"case_id": FieldValue(value="CB-104501", confidence=0.6, source="text")}],
        ),
        static_report=StaticReport(
            sql_sha256="a" * 64, checks=[CheckResult(rule="r", passed=True)]
        ),
        sandbox_report=SandboxReport(
            sql_sha256="a" * 64, expected_rows=1, actual_rows=0, error="x"
        ),
    )


def test_no_keys_means_the_do_nothing_tracer():
    tracer = make_tracer(Settings(_env_file=None))

    assert type(tracer) is Tracer and tracer.enabled is False
    with tracer.node("run-1", "classify") as span:
        span.finish(state_with_values())
    assert tracer.wrap_client("client") == "client"


def test_the_trace_id_is_stable_for_a_run_and_different_between_runs():
    assert trace_id_for("run-1") == trace_id_for("run-1") != trace_id_for("run-2")
    assert len(trace_id_for("run-1")) == 32


def test_a_node_span_is_recorded_in_the_runs_trace():
    lf = FakeLangfuse()
    tracer = LangfuseTracer(lf)

    with tracer.node("run-1", "classify") as span:
        span.finish(state_with_values())

    record = lf.observations[0]
    assert record["name"] == "classify" and record["ended"]
    assert record["trace_context"] == {"trace_id": trace_id_for("run-1")}
    assert record["updates"][0]["output"] == {"status": "received", "flags": 1, "rows": 1}


def test_a_failed_node_is_marked_as_an_error():
    lf = FakeLangfuse()

    with LangfuseTracer(lf).node("run-1", "build_sql") as span:
        span.fail("build_sql failed (RuntimeError).")

    assert lf.observations[0]["updates"][0]["level"] == "ERROR"


def test_each_claude_call_is_a_generation_with_usage_and_content():
    lf = FakeLangfuse()
    client = LangfuseTracer(lf, capture_content=True).wrap_client(fake_llm("E01"))
    content = [
        {"type": "text", "text": "<email_data>Please mark CB-104501</email_data>"},
        {"type": "image", "source": {"type": "base64", "data": "AAAA"}},
    ]

    result = client.call_tool(
        purpose="classify", system="s", content=content, tool={"name": CLASSIFY_TOOL}
    )

    assert result.data["category"] == "chargeback_status_update"
    generation = lf.observations[0]
    assert generation["as_type"] == "generation" and generation["model"] == "fake"
    assert "CB-104501" in generation["input"] and "[image 1]" in generation["input"]
    assert "AAAA" not in str(generation) and "base64" not in str(generation)
    update = generation["updates"][0]
    assert update["usage_details"]["input"] == 10 and update["usage_details"]["output"] == 5
    assert update["output"]["category"] == "chargeback_status_update"
    assert client.model == "fake"


def test_with_content_capture_off_no_text_or_answers_are_sent():
    lf = FakeLangfuse()
    client = LangfuseTracer(lf, capture_content=False).wrap_client(fake_llm("E01"))

    client.call_tool(
        purpose="classify",
        system="s",
        content=[{"type": "text", "text": "secret email text"}],
        tool={"name": CLASSIFY_TOOL},
    )

    generation = lf.observations[0]
    assert generation["input"] is None and generation["updates"][0]["output"] is None
    assert "secret email text" not in str(generation)
    assert generation["updates"][0]["usage_details"]["input"] == 10  # metadata still goes


def test_a_failing_claude_call_is_recorded_and_still_raises():
    lf = FakeLangfuse()
    inner = FakeLLM({CLASSIFY_TOOL: [LLMUnavailable("busy")]})
    client = LangfuseTracer(lf).wrap_client(inner)

    with pytest.raises(LLMUnavailable):
        client.call_tool(purpose="classify", system="", content=[], tool={"name": CLASSIFY_TOOL})

    assert lf.observations[0]["updates"][0]["level"] == "ERROR" and lf.observations[0]["ended"]


def test_scores_describe_the_run():
    lf = FakeLangfuse()

    LangfuseTracer(lf).scores(state_with_values())

    by_name = {s["name"]: s for s in lf.scores}
    assert by_name["min_confidence"]["value"] == 0.6 and by_name["flag_count"]["value"] == 1.0
    assert by_name["static_checks_passed"]["value"] == 1.0
    assert by_name["sandbox_passed"]["value"] == 0.0
    assert all(s["trace_id"] == trace_id_for("run-1") for s in lf.scores)
    assert by_name["sandbox_passed"]["data_type"] == "BOOLEAN"


def test_the_reviewers_decision_is_feedback_on_the_trace():
    lf = FakeLangfuse()
    decision = ReviewDecision(
        decision=DecisionType.EDIT,
        reviewer="Pat",
        edits=[FieldEdit(record=0, field="amount", value="1.00")],
    )

    LangfuseTracer(lf).decision("run-1", decision, "accepted")

    by_name = {s["name"]: s for s in lf.scores}
    assert by_name["reviewer_decision"]["value"] == "edit"
    assert by_name["reviewer_decision"]["data_type"] == "CATEGORICAL"
    assert by_name["reviewer_edits"]["value"] == 1.0


def test_langfuse_trouble_never_reaches_the_run():
    lf = FakeLangfuse(fail=True)
    tracer = LangfuseTracer(lf)

    with tracer.node("run-1", "classify") as span:
        span.finish(state_with_values())
    tracer.scores(state_with_values())
    tracer.decision("run-1", ReviewDecision(decision=DecisionType.APPROVE, reviewer="P"), "ok")
    result = tracer.wrap_client(fake_llm("E01")).call_tool(
        purpose="classify", system="", content=[], tool={"name": CLASSIFY_TOOL}
    )

    assert result.data["category"] == "chargeback_status_update"


def test_shutdown_flushes():
    lf = FakeLangfuse()

    LangfuseTracer(lf).shutdown()

    assert lf.flushed and lf.closed


def test_images_become_placeholders_in_readable_input():
    text = readable_input(
        [
            {"type": "text", "text": "a"},
            {"type": "image", "source": {"data": "ZZZ"}},
            {"type": "image", "source": {"data": "YYY"}},
        ]  # fmt: skip
    )

    assert text == "a\n[image 1]\n[image 2]"


def test_the_graph_records_a_span_per_step_and_a_generation_per_call(tmp_path):
    from support import CATEGORIES, offline_prepare, sample

    from app.graph.deps import GraphDeps
    from app.graph.runner import RunService

    lf = FakeLangfuse()
    tracer = LangfuseTracer(lf)
    settings = Settings(app_db_path=tmp_path / "a.sqlite", runs_dir=tmp_path / "r", _env_file=None)
    deps = GraphDeps(
        client=tracer.wrap_client(fake_llm("E01")),
        categories=CATEGORIES,
        settings=settings,
        runs_dir=settings.runs_dir,
        prepare=offline_prepare,
        tracer=tracer,
    )
    service = RunService(deps)
    try:
        name, data = sample("E01")
        service.start_file(data, name, run_id="run-1")
    finally:
        service.close()

    names = [o["name"] for o in lf.observations]
    assert names == [
        "parse_email", "extract_images", "classify", "classify", "extract_fields", "extract",
        "build_sql", "static_checks", "sandbox_test", "prepare_review", "human_review",
    ]  # fmt: skip
    assert {o["trace_context"]["trace_id"] for o in lf.observations if "trace_context" in o} == {
        trace_id_for("run-1")
    }
    assert [o["as_type"] for o in lf.observations if o["name"] in {"classify", "extract"}].count(
        "generation"
    ) == 2
    assert extraction_answer and classification_answer and entry  # helpers imported for reuse
