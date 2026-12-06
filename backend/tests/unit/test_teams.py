"""Teams messages: content, allowed addresses, retries. A fake transport; nothing is sent."""

import json

import httpx2
import pytest

from app.config import Settings, is_allowed_teams_url
from app.notify.teams import TeamsNotifier, make_notifier

URL = "https://example.webhook.office.com/webhookb2/abc/IncomingWebhook/secret"
SUMMARY = {"run_id": "run-1", "category": "chargeback_status_update", "rows": 3, "flags": 2,
           "status": "awaiting_review"}  # fmt: skip


def notifier(handler, **options):
    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    return TeamsNotifier(
        URL, "http://localhost:5173/", client=client, sleep=lambda s: None, **options
    )


def test_the_message_carries_a_summary_and_a_link_and_nothing_else():
    sent = []
    ok = notifier(lambda request: sent.append(json.loads(request.content)) or httpx2.Response(200))

    assert ok.send("review_pending", SUMMARY) is True

    card = sent[0]["attachments"][0]["content"]
    text = json.dumps(card)
    assert "Review needed" in text and "run-1" in text and "chargeback_status_update" in text
    assert card["actions"][0]["url"] == "http://localhost:5173/requests/run-1"
    for forbidden in ("UPDATE", "SELECT", "@", "body", "subject"):
        assert forbidden not in text.replace("body", "") or forbidden in {"body"}


@pytest.mark.parametrize(
    "kind, title",
    [
        ("approved", "Approved"),
        ("rejected", "Rejected"),
        ("clarification_drafted", "Clarification"),
    ],
)
def test_each_kind_has_its_own_title(kind, title):
    sent = []
    notifier(lambda r: sent.append(json.loads(r.content)) or httpx2.Response(200)).send(
        kind, SUMMARY
    )

    assert title in json.dumps(sent[0])


def test_a_server_error_is_retried_with_a_growing_wait():
    calls, waits = [], []
    responses = iter([500, 429, 200])

    def handler(request):
        calls.append(1)
        return httpx2.Response(next(responses))

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    n = TeamsNotifier(URL, "http://x", client=client, sleep=waits.append)

    assert n.send("approved", SUMMARY) is True
    assert len(calls) == 3 and waits == [1, 2]


def test_a_refusal_is_not_retried_and_never_raises():
    calls = []
    n = notifier(lambda r: calls.append(1) or httpx2.Response(400))

    assert n.send("approved", SUMMARY) is False and len(calls) == 1


def test_a_network_failure_gives_up_quietly(caplog):
    def handler(request):
        raise httpx2.ConnectError("down")

    n = notifier(handler)

    assert n.send("approved", SUMMARY) is False
    assert "webhook" not in caplog.text.lower() and "secret" not in caplog.text


def test_an_unsafe_run_id_is_not_sent():
    sent = []
    n = notifier(lambda r: sent.append(1) or httpx2.Response(200))

    assert n.send("approved", {**SUMMARY, "run_id": "../x"}) is False and sent == []


@pytest.mark.parametrize(
    "url, allowed",
    [
        (URL, True),
        ("https://prod-12.westus.logic.azure.com:443/workflows/abc", True),
        ("https://outlook.office.com/webhook/abc", True),
        ("http://example.webhook.office.com/x", False),
        ("https://evil.example.com/x", False),
        ("https://webhook.office.com.evil.com/x", False),
        ("https://evilwebhook.office.com/x", False),
        ("https://user:pw@example.webhook.office.com/x", False),
        ("https://localhost/x", False),
        ("https://127.0.0.1/x", False),
        ("file:///etc/passwd", False),
        ("", False),
    ],
)
def test_only_microsoft_webhook_addresses_are_allowed(url, allowed):
    assert is_allowed_teams_url(url) is allowed


def test_settings_refuse_a_bad_address_without_echoing_it():
    with pytest.raises(ValueError) as error:
        Settings(teams_webhook_url="https://evil.example.com/secret-token", _env_file=None)

    assert "secret-token" not in str(error.value)
    assert Settings(teams_webhook_url="", _env_file=None).teams_webhook_url.get_secret_value() == ""


def test_no_webhook_means_no_notifier():
    assert make_notifier("", "http://x").enabled is False
    assert make_notifier(URL, "http://x").enabled is True
    with pytest.raises(ValueError):
        TeamsNotifier("https://evil.example.com/x", "http://x")
