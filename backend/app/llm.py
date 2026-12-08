"""Claude on Amazon Bedrock with schema-validated output.

Every LLM call in this app returns a Pydantic object, never free text: results flow into
typed columns and code, so the model's output must validate before anything uses it.
"""

from __future__ import annotations

import hashlib
import json
from typing import TypeVar

from pydantic import BaseModel

from .config import settings

T = TypeVar("T", bound=BaseModel)


class ModelDeclined(RuntimeError):
    """Raised when every configured model declines the request."""


_client = None


def _get_client():
    global _client
    if _client is None:
        if settings.claude_endpoint == "runtime":
            from anthropic import AnthropicBedrock

            _client = AnthropicBedrock(
                aws_region=settings.aws_region, timeout=settings.llm_timeout, max_retries=2
            )
        else:
            from anthropic import AnthropicBedrockMantle

            _client = AnthropicBedrockMantle(
                aws_region=settings.aws_region, timeout=settings.llm_timeout, max_retries=2
            )
    return _client


def structured(system: str, user: str, output: type[T], max_tokens: int = 16000) -> tuple[T, str]:
    """Ask Claude for an answer that must match `output`. Returns (parsed, model_used).

    If the main model declines (stop_reason == "refusal"), the same request is retried once on
    the fallback model. Server-side fallbacks are not available on Bedrock, so this is done here.
    """
    client = _get_client()
    for model in (settings.claude_model, settings.claude_fallback_model):
        key = _cache_key(model, system, user, output, max_tokens)
        cached = _cache_get(key, output)
        if cached is not None:
            return cached, model
        response = client.messages.parse(
            model=model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_format=output,
            output_config={"effort": settings.claude_effort},
        )
        if response.stop_reason == "refusal":
            continue
        if response.parsed_output is None:
            raise ValueError(f"{model} returned no parsable output (stop_reason={response.stop_reason})")
        _cache_put(key, model, response.parsed_output)
        return response.parsed_output, model
    raise ModelDeclined("All configured models declined this request")


def _cache_key(model: str, system: str, user: str, output: type[BaseModel], max_tokens: int) -> str:
    schema = json.dumps(output.model_json_schema(), sort_keys=True)
    raw = "\x1f".join([model, settings.claude_effort, str(max_tokens), system, user, schema])
    return hashlib.sha256(raw.encode()).hexdigest()


def _cache_get(key: str, output: type[T]) -> T | None:
    if not settings.llm_cache:
        return None
    from .db import connect

    with connect() as conn:
        row = conn.execute("SELECT output FROM llm_cache WHERE key=%s", (key,)).fetchone()
    return output.model_validate(row["output"]) if row else None


def _cache_put(key: str, model: str, parsed: BaseModel) -> None:
    if not settings.llm_cache:
        return
    from .db import connect

    with connect() as conn:
        conn.execute(
            "INSERT INTO llm_cache (key, model, output) VALUES (%s,%s,%s) ON CONFLICT (key) DO NOTHING",
            (key, model, parsed.model_dump_json()),
        )
