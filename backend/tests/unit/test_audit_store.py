"""The audit store: rows, ordering, threads and restart recovery."""

import threading

import pytest

from app.audit.store import AuditStore
from app.models.reports import DecisionType, FieldEdit, ReviewDecision
from app.models.state import RequestState, RunEvent, RunStatus


@pytest.fixture
def store(tmp_path):
    return AuditStore(tmp_path / "audit.sqlite")


def test_a_run_is_created_updated_and_read_back(store):
    store.create_request("run-1", "mail.eml")
    state = RequestState(run_id="run-1", status=RunStatus.AWAITING_REVIEW, flags=["a", "b"])

    store.sync_from_state(state)

    row = store.get_request("run-1")
    assert (row["status"], row["flag_count"], row["source_name"]) == (
        "awaiting_review",
        2,
        "mail.eml",
    )
    assert store.get_request("run-2") is None


def test_events_come_back_in_order_and_after_a_given_point(store):
    store.create_request("run-1", None)
    ids = [store.add_event("run-1", RunEvent(node="n", message=f"m{i}")) for i in range(5)]

    assert ids == sorted(ids)
    rest = store.events_after("run-1", ids[1])
    assert [e["message"] for e in rest] == ["m2", "m3", "m4"]
    assert store.events_after("run-1", ids[-1]) == []
    assert store.events_after("run-2", 0) == []


def test_every_decision_is_kept_with_its_outcome(store):
    store.create_request("run-1", None)
    edit = ReviewDecision(
        decision=DecisionType.EDIT,
        reviewer="Pat",
        edits=[FieldEdit(record=0, field="amount", value="1.00")],
    )
    approve = ReviewDecision(decision=DecisionType.APPROVE, reviewer="Sam")

    store.record_decision("run-1", approve, "refused", "checks failed")
    store.record_decision("run-1", edit, "accepted")

    rows = store.decisions("run-1")
    assert [(r["kind"], r["outcome"], r["reviewer"]) for r in rows] == [
        ("approve", "refused", "Sam"),
        ("edit", "accepted", "Pat"),
    ]
    assert rows[1]["edits"] == [{"record": 0, "field": "amount", "value": "1.00"}]
    # only an accepted decision is written onto the run
    assert store.get_request("run-1")["decision"] == "edit"


def test_runs_cut_off_by_a_restart_are_marked_failed(store):
    for run_id, status in [("a", RunStatus.PROCESSING), ("b", RunStatus.AWAITING_REVIEW)]:
        store.create_request(run_id, None)
        store.set_status(run_id, status)
    store.create_request("c", None)  # still "received"

    assert sorted(store.mark_interrupted()) == ["a", "c"]

    assert store.get_request("a")["status"] == "failed"
    assert store.get_request("a")["error"] == "Interrupted by a restart."
    assert store.get_request("b")["status"] == "awaiting_review"


def test_history_is_newest_first_with_paging_and_a_total(store):
    for i in range(5):
        store.create_request(f"run-{i}", None)

    rows, total = store.list_requests(limit=2, offset=1)

    assert total == 5 and len(rows) == 2
    assert [r["run_id"] for r in rows] == ["run-3", "run-2"]


def test_settings_are_saved_and_replaced(store):
    assert store.get_setting("x") is None
    store.set_setting("x", "1")
    store.set_setting("x", "2")

    assert store.get_setting("x") == "2"


def test_many_threads_can_write_at_once(store):
    store.create_request("run-1", None)
    errors = []

    def work(n):
        try:
            for i in range(25):
                store.add_event("run-1", RunEvent(node="n", message=f"{n}-{i}"))
                store.set_status("run-1", RunStatus.PROCESSING)
        except Exception as error:  # a locked database would show up here
            errors.append(error)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert errors == [] and len(store.events_after("run-1", 0, limit=1000)) == 200
