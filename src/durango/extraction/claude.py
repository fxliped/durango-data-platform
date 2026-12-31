"""The one place that calls Claude: image in, validated `ImageExtraction` out.

Docs: https://platform.claude.com/docs/en/build-with-claude/vision and
https://platform.claude.com/docs/en/build-with-claude/structured-outputs
"""

from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

import anthropic
import pydantic
from anthropic.types.beta import BetaMessageParam

from durango.config import get_ai_settings
from durango.extraction.images import PreparedImage
from durango.extraction.schema import ImageExtraction

# Bump when the prompt or the output schema changes: every stored extraction
# records it, so results from different prompts can be told apart and redone
PROMPT_VERSION = "2026-12-30.1"

# Server-side refusal fallback: if the model declines for policy reasons, the API
# re-runs the request on a model Anthropic recommends, inside the same call
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# A schema_enforcement_failed reply can succeed when sent again; once more is
# enough, after that the image itself is the problem
SCHEMA_ATTEMPTS = 2

SYSTEM_PROMPT = """\
You read photos and scans uploaded by humanitarian and crisis-response teams: \
paper registration forms, distribution lists, tally sheets, whiteboards, signs, \
and photos of damage in the field. People will use what you extract to make \
decisions about aid, so accuracy matters more than completeness.

Rules:
- Transcribe exactly what is written, in the original language and spelling. \
Do not translate, correct, normalize units, or reformat numbers and dates.
- Never invent, infer, or fill in a value that is not visibly there. A blank or \
unreadable cell is "".
- When a cell is hard to read, ambiguous, or you are unsure of it, still give \
your best reading and list its position in uncertain_cells. Be generous: a \
person reviews every flagged cell.
- Only set has_table when the image contains rows and columns of data. For a \
photo without a table, has_table is false and the table is empty.
- Keep every row the same length as the header. If a table has no header row, \
name the columns "column_1", "column_2", and so on.
- The description is one or two plain sentences on what the image shows. Tags \
are short lowercase labels for what is visible."""

USER_PROMPT = "Extract the description, tags, and any table from this image."


class ExtractionError(Exception):
    """Base for Claude call failures. `message` is safe to show to users."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class RetryLaterError(ExtractionError):
    """Temporary (rate limit, overload, network): retry the job with backoff."""


class PermanentExtractionError(ExtractionError):
    """Retrying the same request won't help (refusal, bad request, no credentials)."""


@dataclass(frozen=True)
class ClaudeResult:
    extraction: ImageExtraction
    model: str  # the model that actually answered (a fallback may have run)
    request_id: str | None
    input_tokens: int
    output_tokens: int


@lru_cache
def get_client() -> anthropic.Anthropic:
    """One client per process (it holds a connection pool).

    No arguments: the SDK finds credentials itself, from ANTHROPIC_API_KEY or an
    `ant auth login` profile, so no key ever passes through our settings.
    """
    return anthropic.Anthropic()


def classify(err: anthropic.AnthropicError) -> Literal["retry", "permanent"]:
    """Is an SDK error worth retrying later?

    The SDK already retried transient errors (max_retries=2) before raising, so
    "retry" here means "later, with backoff, from the job queue".
    Order matters: most specific classes first.
    """
    if isinstance(err, anthropic.RateLimitError):  # 429
        return "retry"
    if isinstance(err, anthropic.InternalServerError):  # 5xx, incl. 529 overloaded
        return "retry"
    if isinstance(err, anthropic.APIConnectionError):  # network, incl. timeouts
        return "retry"
    if isinstance(err, anthropic.APIStatusError):
        # An error event inside a stream arrives as a plain APIStatusError with
        # status 200, so look at the error type the API sent
        if err.type in ("rate_limit_error", "overloaded_error", "api_error"):
            return "retry"
        # 400 bad request, 401 auth, 403 permission, 404 model, 413 too large...
        return "permanent"
    # CredentialsError (no key / no `ant auth login`) and anything else from the SDK
    return "permanent"


def _user_message(err: anthropic.AnthropicError) -> str:
    """Short and non-technical: this ends up in the upload's error_message."""
    if isinstance(err, anthropic.CredentialsError | anthropic.AuthenticationError):
        return (
            "AI extraction isn't set up on this server (no valid Anthropic credentials)"
        )
    if isinstance(err, anthropic.PermissionDeniedError):
        return "The AI service refused this server's credentials"
    if isinstance(err, anthropic.NotFoundError):
        return "The configured AI model isn't available"
    if isinstance(err, anthropic.BadRequestError):
        # e.g. Opus 5.6 on a zero-data-retention org; details are in the server logs
        return "The AI service rejected the request"
    if classify(err) == "retry":
        return "The AI service is busy or unreachable; try again later"
    return "The AI service returned an error"


def _user_message_param(image: PreparedImage) -> BetaMessageParam:
    return {
        "role": "user",
        "content": [
            # image before the text: Claude reads better that way round
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": image.media_type,
                    "data": image.data_base64,
                },
            },
            {"type": "text", "text": USER_PROMPT},
        ],
    }


def extract(
    image: PreparedImage, client: anthropic.Anthropic | None = None
) -> ClaudeResult:
    """Send one image to Claude and return what it read.

    Raises RetryLaterError or PermanentExtractionError; nothing else from the SDK.
    """
    client = client or get_client()
    settings = get_ai_settings()
    for _attempt in range(SCHEMA_ATTEMPTS):
        try:
            # Streaming: a big table plus thinking can take minutes, and a long
            # non-streaming request can hit HTTP timeouts. get_final_message()
            # assembles the whole reply for us.
            with client.beta.messages.stream(
                model=settings.model,
                max_tokens=settings.max_output_tokens,
                system=SYSTEM_PROMPT,
                messages=[_user_message_param(image)],
                # Opus 5.6 always thinks; effort sets how hard (default medium)
                output_config={"effort": settings.effort},
                # Structured outputs: the SDK sends the JSON Schema of this model
                # and parses the reply into it. This is the SDK helper's typed
                # argument, not the deprecated API field: the SDK (2.25) merges it
                # into output_config.format on the wire, next to effort. Docs:
                # claude-api skill, python/claude-api/tool-use.md "Structured Outputs"
                output_format=ImageExtraction,
                betas=[FALLBACK_BETA],
                fallbacks="default",
            ) as stream:
                message = stream.get_final_message()
                request_id = stream.request_id
        except pydantic.ValidationError:
            # The SDK couldn't parse the reply (cut-short JSON): same as a schema failure
            continue
        except anthropic.AnthropicError as err:
            if classify(err) == "retry":
                raise RetryLaterError(_user_message(err)) from err
            raise PermanentExtractionError(_user_message(err)) from err

        # Always check stop_reason before using the output
        if message.stop_reason == "schema_enforcement_failed":
            continue  # discard the reply and ask again
        if message.stop_reason == "refusal":
            # Even the fallback model declined; asking again won't change that
            raise PermanentExtractionError(
                "The AI declined to read this image. A person needs to enter the data."
            )
        if message.stop_reason == "max_tokens":
            raise PermanentExtractionError(
                "The table in this image is too large to read in one pass"
            )
        if message.stop_reason != "end_turn" or message.parsed_output is None:
            raise PermanentExtractionError("The AI returned no usable answer")

        return ClaudeResult(
            extraction=message.parsed_output,
            model=message.model,
            request_id=request_id,
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
        )

    raise PermanentExtractionError(
        "The AI couldn't produce a consistent reading of this image"
    )
