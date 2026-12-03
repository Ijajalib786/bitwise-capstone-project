"""The Claude client, tested against a fake HTTP connection: no internet, no credits."""

import json
import logging

import httpx2
import pytest

from app.config import Settings
from app.llm.client import AnthropicClient
from app.llm.errors import LLMBadOutput, LLMNoToolCall, LLMRequestRejected, LLMUnavailable

KEY = "sk-test-SECRET123"
TOOL = {"name": "report_classification", "description": "d", "input_schema": {"type": "object"}}
CONTENT = [{"type": "text", "text": "hello"}]
# The SDK waits for this long before retrying, so the tests do not sleep
FAST_RETRY = {"retry-after-ms": "1"}


def ok(data=None, *, stop_reason="tool_use", blocks=None, usage=None) -> httpx2.Response:
    body = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "test-model",
        "content": blocks
        if blocks is not None
        else [{"type": "tool_use", "id": "tu_1", "name": TOOL["name"], "input": data or {"a": 1}}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": usage or {"input_tokens": 12, "output_tokens": 7},
    }
    return httpx2.Response(200, json=body, headers={"request-id": "req_abc"})


def error(status: int, message="boom", kind="api_error") -> httpx2.Response:
    return httpx2.Response(
        status,
        json={"type": "error", "error": {"type": kind, "message": message}},
        headers={**FAST_RETRY, "request-id": "req_err1"},
    )


class Server:
    """Plays back prepared responses, in order, and remembers every request."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        return response


def client_for(server: Server, *, retries=2, key=KEY, **options) -> AnthropicClient:
    http = httpx2.Client(transport=httpx2.MockTransport(server))
    return AnthropicClient(key, "test-model", max_retries=retries, http_client=http, **options)


def call(client: AnthropicClient):
    return client.call_tool(purpose="classify", system="SYSTEM", content=CONTENT, tool=TOOL)


def test_a_successful_call_returns_the_tool_input_and_the_record():
    server = Server(ok({"category": "x"}))

    result = call(client_for(server))

    assert result.data == {"category": "x"}
    record = result.record
    assert (record.purpose, record.model) == ("classify", "test-model")
    assert (record.input_tokens, record.output_tokens) == (12, 7)
    assert record.request_id == "req_abc" and record.attempts == 1 and record.latency_ms >= 0


def sent_bodies(server: Server) -> list[dict]:
    return [json.loads(request.content) for request in server.requests]


def test_the_request_offers_one_tool_with_automatic_choice_and_no_thinking():
    server = Server(ok())

    call(client_for(server))

    sent = sent_bodies(server)[0]
    assert sent["model"] == "test-model" and sent["system"] == "SYSTEM"
    assert sent["tools"] == [TOOL]
    # Newer models refuse a forced tool, so the default lets the model decide
    assert sent["tool_choice"] == {"type": "auto"}
    assert sent["thinking"] == {"type": "disabled"}
    assert sent["messages"] == [{"role": "user", "content": CONTENT}]
    assert sent["max_tokens"] == 4096 and "temperature" not in sent
    headers = server.requests[0].headers  # newer SDKs send the key as an authorization header
    assert KEY in (headers.get("x-api-key") or headers.get("authorization") or "")


def test_a_forced_tool_can_be_requested_for_models_that_allow_it():
    server = Server(ok())

    call(client_for(server, force_tool=True))

    assert sent_bodies(server)[0]["tool_choice"] == {"type": "tool", "name": TOOL["name"]}


def test_a_model_that_rejects_a_forced_tool_falls_back_and_remembers():
    refusal = error(400, 'tool_choice: type "tool" and "any" are not supported for this model.')
    server = Server(refusal, ok(), ok())
    client = client_for(server, force_tool=True)

    first, second = call(client), call(client)

    assert first.record.attempts == 2 and second.record.attempts == 1
    bodies = sent_bodies(server)
    assert [b["tool_choice"]["type"] for b in bodies] == ["tool", "auto", "auto"]


def test_a_model_that_rejects_the_thinking_setting_gets_it_dropped_for_good():
    refusal = error(400, "thinking: disabled is not supported for this model.")
    server = Server(refusal, ok(), ok())
    client = client_for(server)

    call(client)
    call(client)

    bodies = sent_bodies(server)
    assert "thinking" in bodies[0] and "thinking" not in bodies[1] and "thinking" not in bodies[2]
    assert len(bodies) == 3  # one wasted request, then never again


def test_both_settings_can_be_dropped_in_one_call():
    server = Server(
        error(400, "thinking: not supported"),
        error(400, "tool_choice: type tool is not supported"),
        ok(),
    )

    result = call(client_for(server, force_tool=True))

    final = sent_bodies(server)[-1]
    assert "thinking" not in final and final["tool_choice"] == {"type": "auto"}
    assert result.record.attempts == 3


def test_an_unrelated_bad_request_is_not_retried_with_changes():
    server = Server(error(400, "messages: too many images"))

    with pytest.raises(LLMRequestRejected, match="too many images"):
        call(client_for(server))

    assert len(server.requests) == 1


def test_a_rejection_message_is_the_apis_own_words_with_the_request_id_and_no_json():
    server = Server(error(400, "max_tokens: must be positive", "invalid_request_error"))

    with pytest.raises(LLMRequestRejected) as raised:
        call(client_for(server))

    message = str(raised.value)
    assert (
        message == "Anthropic rejected the request: max_tokens: must be positive (request req_err1)"
    )
    assert "{" not in message and "Error code" not in message


def test_cache_token_counts_are_recorded_when_present():
    usage = {
        "input_tokens": 5,
        "output_tokens": 2,
        "cache_read_input_tokens": 100,
        "cache_creation_input_tokens": 40,
    }

    record = call(client_for(Server(ok(usage=usage)))).record

    assert (record.cache_read_tokens, record.cache_write_tokens) == (100, 40)


@pytest.mark.parametrize("status", [429, 500, 529])
def test_busy_and_server_errors_are_retried_and_then_succeed(status):
    server = Server(error(status), ok({"done": True}))

    result = call(client_for(server))

    assert result.data == {"done": True}
    assert len(server.requests) == 2 and result.record.attempts == 2


def test_retries_stop_and_report_unavailable():
    server = Server(error(500))

    with pytest.raises(LLMUnavailable, match="HTTP 500"):
        call(client_for(server, retries=2))

    assert len(server.requests) == 3  # the first try and two retries


def test_a_rate_limit_that_never_clears_is_reported_as_unavailable():
    with pytest.raises(LLMUnavailable, match="HTTP 429"):
        call(client_for(Server(error(429, kind="rate_limit_error")), retries=1))


def test_a_network_failure_is_reported_as_unavailable():
    server = Server(httpx2.ConnectError("no route"))

    with pytest.raises(LLMUnavailable, match="Could not reach"):
        call(client_for(server, retries=0))


def test_a_timeout_is_reported_as_unavailable():
    with pytest.raises(LLMUnavailable):
        call(client_for(Server(httpx2.ReadTimeout("slow")), retries=0))


def test_a_rejected_key_is_not_retried_and_never_echoed():
    server = Server(error(401, "invalid x-api-key", "authentication_error"))

    with pytest.raises(LLMRequestRejected) as raised:
        call(client_for(server, retries=3))

    assert len(server.requests) == 1
    assert "API key" in str(raised.value) and KEY not in str(raised.value)
    assert KEY not in repr(raised.value) and raised.value.__cause__ is None


def test_an_unknown_model_is_reported_by_name():
    with pytest.raises(LLMRequestRejected, match="'test-model' was not found"):
        call(client_for(Server(error(404, "model", "not_found_error"))))


def test_a_bad_request_is_rejected_with_the_api_message_and_not_retried():
    server = Server(error(400, "image too large", "invalid_request_error"))

    with pytest.raises(LLMRequestRejected, match="image too large"):
        call(client_for(server))

    assert len(server.requests) == 1


def test_an_answer_cut_off_at_the_token_limit_is_bad_output_but_still_costed():
    with pytest.raises(LLMBadOutput, match="cut off") as raised:
        call(client_for(Server(ok(stop_reason="max_tokens"))))

    assert [r.output_tokens for r in raised.value.records] == [7]


def test_a_reply_without_the_tool_call_is_bad_output():
    text_only = ok(blocks=[{"type": "text", "text": "I would rather chat"}], stop_reason="end_turn")

    with pytest.raises(LLMNoToolCall, match="structured answer") as raised:
        call(client_for(Server(text_only)))

    assert isinstance(raised.value, LLMBadOutput)  # so callers that do not care can catch either
    assert [r.output_tokens for r in raised.value.records] == [7]  # the call is still costed


def test_thinking_text_before_the_tool_call_is_ignored():
    blocks = [
        {"type": "text", "text": "Let me look at the screenshot."},
        {"type": "tool_use", "id": "t", "name": TOOL["name"], "input": {"category": "x"}},
    ]

    assert call(client_for(Server(ok(blocks=blocks)))).data == {"category": "x"}


def test_a_tool_call_for_another_tool_is_bad_output():
    other = ok(blocks=[{"type": "tool_use", "id": "t", "name": "something_else", "input": {}}])

    with pytest.raises(LLMBadOutput):
        call(client_for(Server(other)))


def test_no_key_means_no_call():
    server = Server(ok())

    with pytest.raises(LLMRequestRejected, match="ANTHROPIC_API_KEY"):
        client_for(server, key="  ")

    assert server.requests == []


def test_the_key_never_appears_in_logs(caplog):
    caplog.set_level(logging.DEBUG)
    server = Server(error(500), ok())

    call(client_for(server))
    with pytest.raises(LLMRequestRejected):
        call(client_for(Server(error(401, "bad", "authentication_error"))))

    assert KEY not in caplog.text


def test_the_client_is_built_from_settings_with_a_model_override(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    settings = Settings(_env_file=None)

    client = AnthropicClient.from_settings(settings, model="claude-sonnet-5-5")

    assert client.model == "claude-sonnet-5-5"
    assert AnthropicClient.from_settings(settings).model == settings.anthropic_model
