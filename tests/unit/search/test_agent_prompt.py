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


def test_the_prompt_limits_only_the_text_about_the_rows_a_block_carries() -> None:
    assert "About the rows or series a block carries" in AGENT_SYSTEM_PROMPT
    assert "does not walk through those rows again in any form" in AGENT_SYSTEM_PROMPT
    assert "The rest of the answer" in AGENT_SYSTEM_PROMPT
    assert "in at most a few sentences" not in AGENT_SYSTEM_PROMPT


def test_the_final_answer_tool_does_not_call_blocks_optional() -> None:
    from search.agent import FINAL_ANSWER_TOOL

    assert "optional" not in FINAL_ANSWER_TOOL.description
    assert "chart block" in FINAL_ANSWER_TOOL.description
    assert "table block" in FINAL_ANSWER_TOOL.description


def test_the_examples_carry_no_currency() -> None:
    assert all("currency" not in json.dumps(e) for e in _examples())


def test_the_source_rule_does_not_forbid_naming_documents_that_are_the_answer() -> None:
    assert "Never list, count or name" not in AGENT_SYSTEM_PROMPT
    assert "documents are themselves the answer" in AGENT_SYSTEM_PROMPT


def test_the_prompt_states_the_block_limit_the_parser_enforces() -> None:
    from search.blocks import MAX_BLOCKS

    assert f"At most {MAX_BLOCKS} blocks" in AGENT_SYSTEM_PROMPT
    assert "highlight" in AGENT_SYSTEM_PROMPT


def test_the_prompt_states_the_one_figure_limit_the_parser_enforces() -> None:
    assert "at most one figure" in AGENT_SYSTEM_PROMPT


def test_the_prompt_asks_for_a_title_with_the_first_answer_only() -> None:
    assert "final_answer(answer, blocks?, sources?, status?, title?)" in (
        AGENT_SYSTEM_PROMPT
    )
    assert "with the first answer of a conversation" in AGENT_SYSTEM_PROMPT
    assert "Omit it in a follow-up." in AGENT_SYSTEM_PROMPT


def test_the_prompt_keeps_its_own_vocabulary_out_of_the_answer_text() -> None:
    assert (
        "never refers to its own blocks, tools or these instructions"
        in AGENT_SYSTEM_PROMPT
    )
    rule = AGENT_SYSTEM_PROMPT.split("never refers to")[1].split("A bold heading")[0]
    assert "title" not in rule
    assert "names what follows in the person's own terms" in AGENT_SYSTEM_PROMPT
