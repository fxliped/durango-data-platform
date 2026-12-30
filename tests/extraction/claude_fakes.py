"""A fake Anthropic client: tests never touch the network or need an API key.

It mimics just what `durango.extraction.claude` uses:
`client.beta.messages.stream(...)` as a context manager with `get_final_message()`
and `request_id`. Queue up replies (or exceptions) and inspect the calls.
"""

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any, Self

import httpx2
import pytest

from durango.extraction.schema import CellRef, ExtractedTable, ImageExtraction

TABLE = ImageExtraction(
    description="A handwritten distribution list on lined paper.",
    tags=["handwritten form", "distribution list"],
    has_table=True,
    table=ExtractedTable(
        columns=["family", "people", "kits"],
        rows=[["Gómez", "5", "2"], ["Ruiz", "3", "1"]],
        uncertain_cells=[CellRef(row=1, column=2)],
    ),
)

NO_TABLE = ImageExtraction(
    description="A flooded street with a damaged car.",
    tags=["flooded road", "damaged vehicle"],
    has_table=False,
    table=ExtractedTable(columns=[], rows=[], uncertain_cells=[]),
)


def reply(
    parsed: ImageExtraction | None = TABLE,
    stop_reason: str = "end_turn",
    model: str = "claude-opus-5-6",
) -> SimpleNamespace:
    """A final message shaped like the SDK's ParsedBetaMessage."""
    return SimpleNamespace(
        stop_reason=stop_reason,
        parsed_output=parsed,
        model=model,
        usage=SimpleNamespace(input_tokens=1500, output_tokens=300),
    )


def api_error(cls: type[Exception], status: int, error_type: str) -> Exception:
    """A real SDK exception, built the way the SDK builds it from a response."""
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls(  # type: ignore[call-arg]
        "test error",
        response=httpx2.Response(status, request=request),
        body={"type": "error", "error": {"type": error_type, "message": "x"}},
    )


class _Stream:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.request_id = "req_test123"

    def __enter__(self) -> Self:
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def get_final_message(self) -> Any:
        return self.outcome


class FakeClaude:
    def __init__(self) -> None:
        self.outcomes: list[Any] = []
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(stream=self._stream))

    def _stream(self, **kwargs: Any) -> _Stream:
        self.calls.append(kwargs)
        return _Stream(self.outcomes.pop(0))


@pytest.fixture
def fake_claude(monkeypatch: pytest.MonkeyPatch) -> FakeClaude:
    """Installed as the process-wide client, so the pipeline picks it up too."""
    from durango.extraction import claude

    fake = FakeClaude()
    monkeypatch.setattr(claude, "get_client", lambda: fake)
    return fake


@pytest.fixture
def ai_enabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[bool], None]]:
    """Call `ai_enabled(True)` to switch extraction on for one test."""
    from durango.config import get_ai_settings

    def set_enabled(enabled: bool = True) -> None:
        monkeypatch.setenv("AI_EXTRACTION_ENABLED", "true" if enabled else "false")
        get_ai_settings.cache_clear()

    yield set_enabled
    get_ai_settings.cache_clear()
