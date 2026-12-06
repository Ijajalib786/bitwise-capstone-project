"""The whole flow over HTTP: submit, read, decide, download. Fake Claude, no credits."""

import io
import json
import zipfile

import pytest
from support import FakeNotifier, fake_llm, offline_prepare, sample

from app.llm.errors import LLMUnavailable
from app.llm.fake import FakeLLM
from app.llm.schemas import CLASSIFY_TOOL


def submit(api, email_id="E01", **form):
    name, data = sample(email_id)
    response = api.post_file(data, name, **form)
    assert response.status_code == 202, response.text
    return response.json()["run_id"]


def get(api, run_id):
    response = api.client.get(f"/api/requests/{run_id}")
    assert response.status_code == 200
    return response.json()


def failing_sandbox(category, extracted, run_id, *, settings=None):
    return offline_prepare(category, extracted, run_id, settings=settings, passes=False)


# --- submitting and reading --------------------------------------------------------------------


def test_a_submitted_email_reaches_the_review_pause(make_api):
    api = make_api(fake_llm("E01"))

    run_id = submit(api)
    detail = get(api, run_id)

    assert detail["status"] == "awaiting_review" and detail["waiting_for_decision"]
    assert detail["can_approve"] and detail["blocked_reason"] is None
    assert detail["sql"].rstrip().endswith("ROLLBACK;")
    assert detail["classification"]["category"] == "chargeback_status_update"
    assert detail["email"]["format"] == "eml" and len(detail["images"]) == 1
    assert detail["edits_left"] == 10 and detail["package_ready"] is False
    assert detail["extraction"]["records"][0]["case_id"]["value"] == "CB-104501"


def test_pasted_text_is_accepted(make_api):
    api = make_api(fake_llm("E01"))

    response = api.client.post("/api/requests", data={"text": "Please mark CB-104501 as won."})

    assert response.status_code == 202
    assert get(api, response.json()["run_id"])["email"]["format"] == "pasted"


def test_the_history_lists_runs_and_filters_by_status(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)

    everything = api.client.get("/api/requests").json()
    waiting = api.client.get("/api/requests", params={"status": "awaiting_review"}).json()
    approved = api.client.get("/api/requests", params={"status": "approved"}).json()

    assert everything["total"] == 1 and everything["items"][0]["run_id"] == run_id
    assert everything["items"][0]["row_count"] == 1 and "sql" not in everything["items"][0]
    assert waiting["total"] == 1 and approved["total"] == 0
    assert api.client.get("/api/requests", params={"status": "nonsense"}).status_code == 422
    assert api.client.get("/api/requests", params={"limit": 0}).status_code == 422


def test_the_image_endpoint_serves_only_real_verified_images(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)

    ok = api.client.get(f"/api/requests/{run_id}/images/1")

    assert ok.status_code == 200 and ok.content.startswith(b"\x89PNG")
    assert ok.headers["content-type"] == "image/png"
    for bad in ("0", "2", "99", "-1"):
        assert api.client.get(f"/api/requests/{run_id}/images/{bad}").status_code == 404
    assert api.client.get(f"/api/requests/{run_id}/images/abc").status_code == 422


@pytest.mark.parametrize("bad", ["../etc", "a b", "x" * 65, "run-ZZZ", "..%2f..%2fapp"])
def test_unknown_or_unsafe_run_ids_are_404(make_api, bad):
    api = make_api(fake_llm("E01"))
    for suffix in ("", "/events", "/package", "/images/1"):
        assert api.client.get(f"/api/requests/{bad}{suffix}").status_code == 404
    assert api.decide(bad, "approve").status_code == 404


# --- decisions ---------------------------------------------------------------------------------


def test_approval_gives_a_downloadable_package(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)
    assert api.client.get(f"/api/requests/{run_id}/package").status_code == 404

    response = api.decide(run_id, "approve")

    assert response.status_code == 200
    detail = response.json()
    assert detail["status"] == "approved" and detail["package_ready"]
    assert detail["request"]["reviewer"] == "Pat" and detail["request"]["decision"] == "approve"

    sql = api.client.get(f"/api/requests/{run_id}/package/sql")
    report = api.client.get(f"/api/requests/{run_id}/package/report")
    archive = api.client.get(f"/api/requests/{run_id}/package")
    assert sql.text == detail["sql"] and sql.headers["x-content-type-options"] == "nosniff"
    assert report.json()["review"]["reviewer"] == "Pat"
    assert 'filename="' + run_id + '.zip"' in archive.headers["content-disposition"]
    names = zipfile.ZipFile(io.BytesIO(archive.content)).namelist()
    assert sorted(names) == sorted([f"{run_id}.sql", "report.json"])


def test_rejection_and_clarification(make_api):
    api = make_api(fake_llm("E01", clarify=1))
    first = submit(api)
    rejected = api.decide(first, "reject", reason="Wrong case").json()
    assert rejected["status"] == "rejected" and rejected["package_ready"] is False

    api2 = make_api(fake_llm("E01", clarify=1))
    run_id = submit(api2)
    clarified = api2.decide(run_id, "clarify", note="Which merchant?").json()
    assert clarified["status"] == "clarification_sent"
    assert clarified["clarification_draft"]["subject"] == "More information needed"


def test_an_edit_rebuilds_the_script(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)
    before = get(api, run_id)["sql"]

    edited = api.decide(
        run_id, "edit", edits=[{"record": 0, "field": "amount", "value": "250.00"}]
    ).json()

    assert edited["status"] == "awaiting_review" and edited["can_approve"]
    assert "amount = 250.00" in edited["sql"] and edited["sql"] != before
    assert edited["edits_left"] == 9


def test_a_decision_with_failed_checks_is_refused_and_recorded(make_api):
    api = make_api(fake_llm("E01"), prepare=failing_sandbox)
    run_id = submit(api)
    detail = get(api, run_id)
    assert not detail["can_approve"] and "sandbox" in detail["blocked_reason"]

    response = api.decide(run_id, "approve")

    assert response.status_code == 409 and "Approval refused" in response.json()["detail"]
    after = get(api, run_id)
    assert after["status"] == "awaiting_review" and not after["package_ready"]
    assert [(d["kind"], d["outcome"]) for d in after["decisions"]] == [("approve", "refused")]
    assert api.client.get(f"/api/requests/{run_id}/package").status_code == 404
    assert api.decide(run_id, "reject", reason="No").status_code == 200  # a reject still works


def test_a_bad_edit_target_is_refused(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)

    response = api.decide(run_id, "edit", edits=[{"record": 9, "field": "amount", "value": "1"}])

    assert response.status_code == 409 and "Edit refused" in response.json()["detail"]


def test_a_finished_or_unknown_run_cannot_be_decided_again(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)
    assert api.decide(run_id, "approve").status_code == 200

    assert api.decide(run_id, "approve").status_code == 409
    assert api.decide("run-nope", "approve").status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"decision": "approve"},  # no reviewer
        {"decision": "reject", "reviewer": "Pat"},  # no reason
        {"decision": "maybe", "reviewer": "Pat"},
        {
            "decision": "approve",
            "reviewer": "Pat",
            "edits": [{"record": 0, "field": "a", "value": 1}],
        },
        {"decision": "approve", "reviewer": "Pat", "extra": 1},
    ],
)
def test_invalid_decisions_are_422(make_api, body):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)

    assert api.client.post(f"/api/requests/{run_id}/review", json=body).status_code == 422
    assert get(api, run_id)["status"] == "awaiting_review"


def test_the_server_stamps_the_decision_time(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)

    api.decide(run_id, "approve", timestamp="2000-01-01T00:00:00Z")

    assert get(api, run_id)["decisions"][0]["ts"].startswith("20") is True
    assert not get(api, run_id)["decisions"][0]["ts"].startswith("2000-01-01")


def test_a_decision_while_the_run_is_busy_is_409(make_api):
    api = make_api(fake_llm("E01"))
    run_id = submit(api)
    api.service._claim(run_id)

    assert api.decide(run_id, "approve").status_code == 409
    api.service._release(run_id)
    assert api.decide(run_id, "approve").status_code == 200


# --- uploads -----------------------------------------------------------------------------------


def test_upload_rules(make_api):
    api = make_api(fake_llm("E01"), max_upload_mb=1, max_upload_images=1)
    name, data = sample("E01")
    post = api.client.post

    assert post("/api/requests").status_code == 422  # nothing sent
    both = post("/api/requests", files={"file": (name, data)}, data={"text": "x"})
    assert both.status_code == 422
    big = post("/api/requests", files={"file": ("big.eml", b"x" * (1024 * 1024 + 1))})
    assert big.status_code == 413
    many = post(
        "/api/requests",
        data={"text": "x"},
        files=[("images", ("a.png", b"1")), ("images", ("b.png", b"2"))],
    )
    assert many.status_code == 413
    with_file = post("/api/requests", files=[("file", (name, data)), ("images", ("a.png", b"1"))])
    assert with_file.status_code == 422
    assert post("/api/requests", data={"text": "x" * 200_001}).status_code == 413
    assert post("/api/requests", data={"text": "x", "category": "nonsense"}).status_code == 422
    assert api.client.get("/api/requests").json()["total"] == 0  # none of these started a run


def test_a_file_name_is_display_only(make_api):
    api = make_api(fake_llm("E01"))
    name, data = sample("E01")

    run_id = api.post_file(data, "../../evil\\name.eml").json()["run_id"]

    assert get(api, run_id)["status"] == "awaiting_review"
    assert (api.tmp_path / "runs" / run_id / "source" / "email.bin").exists()
    assert not (api.tmp_path / "evil").exists()


def test_without_a_claude_key_submitting_is_503_but_reading_still_works(make_api):
    api = make_api(fake_llm("E01"), llm_ready=False)
    name, data = sample("E01")

    assert api.post_file(data, name).status_code == 503
    assert api.client.get("/api/health").status_code == 200
    assert api.client.get("/api/requests").status_code == 200


def test_a_failing_claude_call_fails_the_run_not_the_api(make_api):
    api = make_api(FakeLLM({CLASSIFY_TOOL: [LLMUnavailable("Claude is busy")]}))

    run_id = submit(api)
    detail = get(api, run_id)

    assert detail["status"] == "failed" and detail["error"] == "classify failed: Claude is busy"
    assert api.decide(run_id, "approve").status_code == 409


# --- notifications -----------------------------------------------------------------------------


def test_teams_gets_one_message_per_transition(make_api):
    notifier = FakeNotifier()
    api = make_api(fake_llm("E01"), notifier=notifier)
    run_id = submit(api)
    api.decide(run_id, "edit", edits=[{"record": 0, "field": "amount", "value": "250.00"}])
    api.decide(run_id, "approve")

    assert [kind for kind, _ in notifier.sent] == ["review_pending", "approved"]
    summary = notifier.sent[0][1]
    assert summary == {
        "run_id": run_id, "category": "chargeback_status_update", "rows": 1,
        "flags": 0, "status": "awaiting_review",
    }  # fmt: skip
    assert "UPDATE" not in json.dumps(notifier.sent)


def test_teams_can_be_switched_off_and_on(make_api):
    notifier = FakeNotifier()
    api = make_api(fake_llm("E01"), notifier=notifier)
    assert api.client.put("/api/config", json={"teams_enabled": False}).json()["teams"] == {
        "configured": True,
        "enabled": False,
    }

    submit(api)

    assert notifier.sent == []


def test_teams_cannot_be_switched_on_without_a_webhook(make_api):
    api = make_api(fake_llm("E01"))

    assert api.client.put("/api/config", json={"teams_enabled": True}).status_code == 409


# --- templates and configuration -----------------------------------------------------------------


def test_templates_describe_the_request_types(make_api):
    api = make_api(fake_llm("E01"))

    items = api.client.get("/api/templates").json()

    chargeback = next(i for i in items if i["name"] == "chargeback_status_update")
    assert chargeback["target_table"] == "ops.chargebacks" and chargeback["has_sql_template"]
    assert {f["name"] for f in chargeback["record_fields"]} >= {"case_id", "merchant_id"}
    assert next(f for f in chargeback["record_fields"] if f["name"] == "case_id")["role"] == "key"


def test_config_shows_no_secrets_and_validates_changes(make_api):
    api = make_api(fake_llm("E01"))

    config = api.client.get("/api/config").json()

    assert config["confidence_threshold"] == 0.8 and config["teams"]["configured"] is False
    assert set(config["folders"]) == {"runs", "database"}
    text = json.dumps(config).lower()
    assert "key" not in text.replace("claude_configured", "") and "webhook" not in text
    assert (
        api.client.put("/api/config", json={"confidence_threshold": 0.9}).json()[
            "confidence_threshold"
        ]
        == 0.9
    )
    assert api.service.runs.deps.threshold == 0.9
    for bad in ({"confidence_threshold": 1.5}, {"confidence_threshold": -1}, {"folders": "x"},
                {"teams_webhook_url": "https://x"}, {"runs_dir": "/"}):  # fmt: skip
        assert api.client.put("/api/config", json=bad).status_code == 422


def test_the_saved_threshold_survives_a_restart(make_api, tmp_path):
    api = make_api(fake_llm("E01"))
    api.client.put("/api/config", json={"confidence_threshold": 0.55})

    again = make_api(fake_llm("E01"))

    assert again.service.runs.deps.threshold == 0.55
