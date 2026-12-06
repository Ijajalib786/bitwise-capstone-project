"""The live event stream: replay, resume and closing."""

import json

import pytest
from support import fake_llm, sample

from app.api import events as events_module


@pytest.fixture(autouse=True)
def quick_polling(monkeypatch):
    monkeypatch.setattr(events_module, "POLL_SECONDS", 0.01)


def read(api, url, **kwargs):
    """Parse a finished event stream into a list of (event, id, data)."""
    items, current = [], {}
    with api.client.stream("GET", url, **kwargs) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line == "":
                if current:
                    items.append(current)
                current = {}
            elif line.startswith(":"):
                continue
            else:
                key, _, value = line.partition(":")
                current[key] = value.strip()
    return [(i.get("event"), i.get("id"), json.loads(i["data"])) for i in items]


def submit(api, email_id="E01"):
    name, data = sample(email_id)
    return api.post_file(data, name).json()["run_id"]


def test_stored_events_replay_in_order_then_the_status(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)

    items = read(api, f"/api/requests/{run_id}/events", params={"follow": "false"})

    steps = [d for kind, _, d in items if kind == "step"]
    assert [s["node"] for s in steps][:3] == ["parse_email", "extract_images", "classify"]
    assert steps[-1]["node"] == "prepare_review"
    ids = [int(i) for kind, i, _ in items if kind == "step"]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    assert items[-1][0] == "status" and items[-1][2] == {"status": "awaiting_review"}
    assert all("UPDATE" not in json.dumps(d) for _, _, d in items)


def test_a_client_can_resume_after_the_last_event_it_saw(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)
    everything = read(api, f"/api/requests/{run_id}/events", params={"follow": "false"})
    seen = [int(i) for kind, i, _ in everything if kind == "step"]

    by_header = read(
        api,
        f"/api/requests/{run_id}/events",
        params={"follow": "false"},
        headers={"Last-Event-ID": str(seen[3])},
    )
    by_query = read(
        api, f"/api/requests/{run_id}/events", params={"follow": "false", "after": seen[3]}
    )

    expected = seen[4:]
    assert [int(i) for k, i, _ in by_header if k == "step"] == expected
    assert [int(i) for k, i, _ in by_query if k == "step"] == expected


def test_new_events_appear_after_a_decision_and_a_finished_run_closes_the_stream(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)
    api.decide(run_id, "approve")

    # follow is on (the default): the stream must end by itself because the run is finished
    items = read(api, f"/api/requests/{run_id}/events")

    nodes = [d["node"] for kind, _, d in items if kind == "step"]
    assert nodes[-2:] == ["human_review", "finalize"]
    assert items[-1] == ("status", None, {"status": "approved"})


def test_a_failed_run_also_closes_the_stream(make_api):
    from app.llm.errors import LLMUnavailable
    from app.llm.fake import FakeLLM
    from app.llm.schemas import CLASSIFY_TOOL

    api = make_api(FakeLLM({CLASSIFY_TOOL: [LLMUnavailable("busy")]}))
    run_id = submit(api)

    items = read(api, f"/api/requests/{run_id}/events")

    assert items[-1][2] == {"status": "failed"}
    assert any(d["level"] == "error" for kind, _, d in items if kind == "step")


@pytest.mark.parametrize("bad", ["run-nope", "../x", "a b"])
def test_unknown_runs_are_404(make_api, bad):
    api = make_api(fake_llm("E01"))

    assert api.client.get(f"/api/requests/{bad}/events").status_code == 404


def test_one_run_never_sees_another_runs_events(make_api):
    api = make_api(fake_llm("E01"))
    first = submit(api)
    other = api.store.add_event  # a second run's event written straight to the store
    from app.models.state import RunEvent

    other("run-other", RunEvent(node="x", message="secret"))

    items = read(api, f"/api/requests/{first}/events", params={"follow": "false"})

    assert "secret" not in json.dumps(items)
