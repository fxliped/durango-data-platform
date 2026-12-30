"""The Claude call: request shape, stop reasons, and error classification."""

import anthropic
import httpx2
import pydantic
import pytest
from claude_fakes import NO_TABLE, TABLE, FakeClaude, api_error, reply

from durango.extraction import claude
from durango.extraction.images import PreparedImage

IMAGE = PreparedImage("image/jpeg", "aGVsbG8=", 10, 10)


def test_success_returns_extraction_and_usage(fake_claude: FakeClaude) -> None:
    fake_claude.outcomes = [reply(TABLE)]
    result = claude.extract(IMAGE)
    assert result.extraction == TABLE
    assert result.request_id == "req_test123"
    assert (result.input_tokens, result.output_tokens) == (1500, 300)
    assert result.model == "claude-opus-5-6"


def test_request_shape(fake_claude: FakeClaude) -> None:
    fake_claude.outcomes = [reply(NO_TABLE)]
    claude.extract(IMAGE)
    call = fake_claude.calls[0]
    assert call["model"] == "claude-opus-5-6"
    assert call["output_config"] == {"effort": "medium"}
    assert call["output_format"] is claude.ImageExtraction
    assert call["betas"] == [claude.FALLBACK_BETA]
    assert call["fallbacks"] == "default"
    assert "thinking" not in call and "temperature" not in call
    image_block, text_block = call["messages"][0]["content"]
    assert image_block["source"] == {
        "type": "base64",
        "media_type": "image/jpeg",
        "data": "aGVsbG8=",
    }
    assert text_block["type"] == "text"


def test_refusal_is_permanent_and_not_retried(fake_claude: FakeClaude) -> None:
    fake_claude.outcomes = [reply(None, stop_reason="refusal")]
    with pytest.raises(claude.PermanentExtractionError, match="declined"):
        claude.extract(IMAGE)
    assert len(fake_claude.calls) == 1


def test_schema_failure_is_retried_once_then_succeeds(fake_claude: FakeClaude) -> None:
    fake_claude.outcomes = [
        reply(None, stop_reason="schema_enforcement_failed"),
        reply(TABLE),
    ]
    assert claude.extract(IMAGE).extraction == TABLE
    assert len(fake_claude.calls) == 2


def test_schema_failure_twice_is_permanent(fake_claude: FakeClaude) -> None:
    bad_json = pydantic.ValidationError.from_exception_data("ImageExtraction", [])
    fake_claude.outcomes = [
        reply(None, stop_reason="schema_enforcement_failed"),
        bad_json,  # parse() raising on cut-short JSON counts the same
    ]
    with pytest.raises(claude.PermanentExtractionError, match="consistent"):
        claude.extract(IMAGE)


@pytest.mark.parametrize(
    ("stop_reason", "parsed", "match"),
    [
        ("max_tokens", None, "too large"),
        ("end_turn", None, "no usable answer"),
        ("pause_turn", TABLE, "no usable answer"),
    ],
)
def test_other_stops_are_permanent(
    fake_claude: FakeClaude, stop_reason: str, parsed: object, match: str
) -> None:
    fake_claude.outcomes = [reply(parsed, stop_reason=stop_reason)]  # type: ignore[arg-type]
    with pytest.raises(claude.PermanentExtractionError, match=match):
        claude.extract(IMAGE)


REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.mark.parametrize(
    ("error", "kind"),
    [
        (api_error(anthropic.RateLimitError, 429, "rate_limit_error"), "retry"),
        (api_error(anthropic.OverloadedError, 529, "overloaded_error"), "retry"),
        (api_error(anthropic.InternalServerError, 500, "api_error"), "retry"),
        (anthropic.APITimeoutError(request=REQUEST), "retry"),
        (anthropic.APIConnectionError(request=REQUEST), "retry"),
        # an error event mid-stream: status 200, so only the type tells us
        (api_error(anthropic.APIStatusError, 200, "overloaded_error"), "retry"),
        (
            api_error(anthropic.BadRequestError, 400, "invalid_request_error"),
            "permanent",
        ),
        (
            api_error(anthropic.AuthenticationError, 401, "authentication_error"),
            "permanent",
        ),
        (
            api_error(anthropic.PermissionDeniedError, 403, "permission_error"),
            "permanent",
        ),
        (api_error(anthropic.NotFoundError, 404, "not_found_error"), "permanent"),
        (
            api_error(anthropic.ContentTooLargeError, 413, "request_too_large"),
            "permanent",
        ),
        (anthropic.CredentialsError("no credentials"), "permanent"),
    ],
)
def test_classify(error: anthropic.AnthropicError, kind: str) -> None:
    assert claude.classify(error) == kind


@pytest.mark.parametrize(
    ("error", "exc", "match"),
    [
        (
            api_error(anthropic.OverloadedError, 529, "overloaded_error"),
            claude.RetryLaterError,
            "busy",
        ),
        (anthropic.CredentialsError("none"), claude.PermanentExtractionError, "set up"),
        (
            api_error(anthropic.PermissionDeniedError, 403, "permission_error"),
            claude.PermanentExtractionError,
            "refused",
        ),
        (
            api_error(anthropic.NotFoundError, 404, "not_found_error"),
            claude.PermanentExtractionError,
            "model",
        ),
        (
            api_error(anthropic.BadRequestError, 400, "invalid_request_error"),
            claude.PermanentExtractionError,
            "rejected",
        ),
        (
            api_error(anthropic.ContentTooLargeError, 413, "request_too_large"),
            claude.PermanentExtractionError,
            "returned an error",
        ),
    ],
)
def test_sdk_errors_become_our_two_kinds(
    fake_claude: FakeClaude,
    error: Exception,
    exc: type[claude.ExtractionError],
    match: str,
) -> None:
    fake_claude.outcomes = [error]
    with pytest.raises(exc, match=match) as info:
        claude.extract(IMAGE)
    assert info.value.message  # user-facing text is always set


def test_default_client_needs_no_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    # constructing the client sends nothing; just check it's built once and cached
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key-not-real")
    claude.get_client.cache_clear()
    try:
        assert claude.get_client() is claude.get_client()
    finally:
        claude.get_client.cache_clear()
