"""The response cache: identical prompts call Bedrock once. Needs Postgres."""

from types import SimpleNamespace

import pytest

from app import llm
from app.models import ComplianceJudgment
from tests.test_end_to_end import _db_available

pytestmark = pytest.mark.skipif(not _db_available(), reason="needs Postgres")


def test_identical_prompt_is_served_from_cache(monkeypatch):
    from pathlib import Path

    from app.db import connect

    with connect() as conn:
        conn.execute((Path(llm.__file__).parent / "schema.sql").read_text())
    calls = []
    answer = ComplianceJudgment(status="compliant", offered_value="X", evidence_id=1, rationale="r")

    class Messages:
        def parse(self, **kwargs):
            calls.append(kwargs)
            assert kwargs["output_config"] == {"effort": llm.settings.claude_effort}
            return SimpleNamespace(stop_reason="end_turn", parsed_output=answer)

    monkeypatch.setattr(llm, "_get_client", lambda: SimpleNamespace(messages=Messages()))
    user = f"cache test {id(calls)}"
    first, _ = llm.structured("sys", user, ComplianceJudgment)
    second, _ = llm.structured("sys", user, ComplianceJudgment)
    assert len(calls) == 1
    assert second == first == answer
