"""The answering agent's prompt teaches blocks the parser keeps.

A block that is not well formed is dropped without a word, so the shapes and
examples the prompt gives must be ones the parser accepts.
"""

from __future__ import annotations

import json
import re

from search.agent_prompt import AGENT_SYSTEM_PROMPT
from search.blocks import validate_agent_blocks


def _examples() -> list[dict[str, object]]:
    return [
        json.loads(line)
        for line in AGENT_SYSTEM_PROMPT.splitlines()
        if line.startswith('{"type": ')
    ]


def test_every_example_block_in_the_prompt_is_kept_by_the_parser() -> None:
    examples = _examples()

    assert {e["type"] for e in examples} >= {"chart", "table"}
    assert len(validate_agent_blocks(examples)) == len(examples)


def test_every_block_type_the_parser_reads_is_described() -> None:
    for kind in ("figure", "facts", "table", "chart", "timeline", "svg"):
        assert re.search(rf"^- {kind}: ", AGENT_SYSTEM_PROMPT, re.M), kind


def test_the_answer_text_is_not_taught_a_table_syntax() -> None:
    assert "|---|" not in AGENT_SYSTEM_PROMPT
