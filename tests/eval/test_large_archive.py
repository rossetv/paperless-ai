"""Questions over more matching documents than one answer reads.

The model is scripted, so these check what reached the answer step and the
coverage the result reports, never the prose.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from search.models import SearchResult
from search.wire import to_search_response
from store import StoreError
from store.reader import StoreReader
from store.writer import StoreWriter
from tests.eval.archive import DIMENSIONS, FakeEmbeddingClient, RecordingLLM
from tests.eval.large_archive import GAS_PAGES, UTILITIES, bill_id, seed_large_archive
from tests.helpers.factories import make_search_settings
from tests.helpers.llm import _make_spec, planner_response_json
from tests.helpers.search import build_search_core

ELECTRIC, GAS, WATER = UTILITIES
TOP_K = 4
READ_TOKENS = 48_000
# Small enough that a year of bills cannot all be read whole: a bill is about
# 22 tokens, and a small set is read within twice this.
TIGHT = 100


@pytest.fixture(scope="module")
def archive(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Any, Any]]:
    path: Path = tmp_path_factory.mktemp("large") / "index.db"
    settings = make_search_settings(
        INDEX_DB_PATH=str(path),
        EMBEDDING_DIMENSIONS=DIMENSIONS,
        SEARCH_TOP_K=TOP_K,
        SEARCH_LOOKUP_READ_TOKENS=READ_TOKENS,
    )
    writer = StoreWriter(settings)
    try:
        seed_large_archive(writer)
    finally:
        writer.close()
    reader = StoreReader(settings)
    yield settings, reader
    reader.close()


def _ask(
    archive: tuple[Any, Any],
    query: str,
    specs: list[dict[str, object]],
    synth: dict[str, object],
    order: str | None = None,
    set_question: bool | None = None,
    replies: list[dict[str, object]] | None = None,
    replan: list[dict[str, object]] | None = None,
    recorder: list[RecordingLLM] | None = None,
    history: tuple[tuple[str, str], ...] = (),
    **overrides: Any,
) -> tuple[SearchResult, str]:
    """Answer *query* with a scripted plan and reply; return the result and the
    last prompt the answer step was sent.

    A *set_question* of None leaves the field out of the plan, as a planner
    without a schema may. *replies* go before *synth*, *replan* is the
    re-plan's specs, and *recorder* receives the scripted model.
    """
    settings, reader = archive
    plan = json.loads(planner_response_json(specs=specs))
    plan["order"] = order
    if set_question is not None:
        plan["set_question"] = set_question
    llm = RecordingLLM(
        json.dumps(plan),
        [json.dumps(reply) for reply in [*(replies or []), synth]],
        replan_response=(
            json.dumps({**plan, "specs": replan}) if replan is not None else None
        ),
    )
    if recorder is not None:
        recorder.append(llm)
    if overrides:
        settings = make_search_settings(
            **{
                "INDEX_DB_PATH": settings.INDEX_DB_PATH,
                "EMBEDDING_DIMENSIONS": DIMENSIONS,
                "SEARCH_TOP_K": TOP_K,
                "SEARCH_LOOKUP_READ_TOKENS": READ_TOKENS,
                **overrides,
            }
        )
    core = build_search_core(
        settings=settings,
        llm_client=llm,
        store_reader=reader,
        embedding_client=FakeEmbeddingClient(),
    )
    result = core.answer(query, history=history)
    return result, llm.synthesiser_prompts[-1] if llm.synthesiser_prompts else ""


def _read_ids(prompt: str) -> set[int]:
    """The documents the answer step read, not those it has only notes on."""
    data = prompt.split("<<<NOTES ")[0]
    return {int(n) for n in re.findall(r"^\[(\d+)\]", data, re.MULTILINE)}


def _whole_ids(prompt: str) -> set[int]:
    """The documents the answer step read whole."""
    data = prompt.split("<<<NOTES ")[0]
    in_part = {int(n) for n in re.findall(r"^\[(\d+)\].*\(read in part\)", data, re.M)}
    return _read_ids(prompt) - in_part


def _noted_ids(prompt: str) -> set[int]:
    """The documents the answer step was given only a note on."""
    _, _, notes = prompt.partition("<<<NOTES ")
    return {int(n) for n in re.findall(r"^\[(\d+)\]", notes, re.MULTILINE)}


def _year_spec(utility: Any, year: int, **dates: str) -> dict[str, object]:
    return _make_spec(
        semantic=f"{utility.kind} bill {year}",
        correspondent=utility.name,
        date_from=dates.get("date_from", f"{year}-01-01"),
        date_to=dates.get("date_to", f"{year}-12-31"),
    )


def _total_reply(ids: list[int]) -> dict[str, object]:
    return {
        "outcome": "answered",
        "answer": "You paid this much [x].",
        "citations": ids,
        "answer_status": "direct",
        "blocks": [
            {
                "type": "figure",
                "value": "£600.00",
                "label": "Paid for the year",
                "aggregate": True,
                "cite": ids,
            },
            {
                "type": "table",
                "title": "",
                "currency": "GBP",
                "columns": [
                    {"label": "Bill", "kind": "text"},
                    {"label": "Amount", "kind": "money"},
                ],
                "rows": [{"cells": [f"Bill {n}", 50.5], "cite": [n]} for n in ids],
                "total": {"label": "Total"},
            },
        ],
    }


def test_a_yearly_total_reports_the_whole_year_and_drops_the_sum(
    archive: tuple[Any, Any],
) -> None:
    year_ids = [bill_id(ELECTRIC, 2025, m) for m in range(1, 13)]
    result, prompt = _ask(
        archive,
        "What did I pay for electricity in total in 2025?",
        [
            _year_spec(ELECTRIC, 2025),
            _make_spec(mode="keyword", keywords=["electricity"], semantic=None),
        ],
        _total_reply(year_ids),
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )

    assert result.coverage is not None
    assert result.coverage.matched == 12
    assert result.coverage.basis == "filters"
    read = len(_whole_ids(prompt) & set(year_ids))
    assert result.coverage.read == read < 12
    assert "Documents matching the filters: 12." in prompt
    assert f"You are reading {read} of them." in prompt
    kinds = [block["type"] for block in result.blocks]
    assert "figure" not in kinds
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] is None
    # The scripted answer called itself direct; it read part of the year.
    assert result.answer_status == "partial"


def test_a_total_over_every_matching_bill_keeps_its_sum(
    archive: tuple[Any, Any],
) -> None:
    quarter = [bill_id(WATER, 2024, m) for m in (1, 2, 3)]
    result, _prompt = _ask(
        archive,
        "What did I pay for water in total in the first quarter of 2024?",
        [_year_spec(WATER, 2024, date_to="2024-03-31")],
        _total_reply(quarter),
    )

    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (3, 3)
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] == {"label": "Total"}
    assert any(block["type"] == "figure" for block in result.blocks)


def test_the_latest_bill_reaches_the_answer_step_by_date(
    archive: tuple[Any, Any],
) -> None:
    newest = bill_id(GAS, 2025, 12)
    _result, prompt = _ask(
        archive,
        "When did my latest gas bill arrive?",
        [_make_spec(semantic="gas bill", correspondent=GAS.name)],
        {"outcome": "answered", "answer": "On 5 December 2025.", "citations": [newest]},
        order="newest",
    )

    assert newest in _read_ids(prompt)


def test_the_oldest_bill_reaches_the_answer_step_by_date(
    archive: tuple[Any, Any],
) -> None:
    oldest = bill_id(GAS, 2023, 1)
    _result, prompt = _ask(
        archive,
        "When did my first gas bill arrive?",
        [_make_spec(semantic="gas bill", correspondent=GAS.name)],
        {"outcome": "answered", "answer": "On 5 January 2023.", "citations": [oldest]},
        order="oldest",
    )

    assert oldest in _read_ids(prompt)


def test_a_list_of_every_bill_reports_its_coverage_on_the_wire(
    archive: tuple[Any, Any],
) -> None:
    year_ids = [bill_id(WATER, 2024, m) for m in range(1, 13)]
    result, _prompt = _ask(
        archive,
        "List every bill from Rillwater Water in 2024",
        [_year_spec(WATER, 2024)],
        {"outcome": "answered", "answer": "These bills [x].", "citations": year_ids},
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )

    coverage = to_search_response(result).model_dump()["coverage"]
    assert coverage["matched"] == 12
    assert coverage["basis"] == "filters"
    assert 0 < coverage["read"] < 12


def test_an_uncounted_total_is_not_passed_off_as_complete(
    archive: tuple[Any, Any],
) -> None:
    every = [bill_id(GAS, year, m) for year in (2023, 2024, 2025) for m in range(1, 13)]
    result, prompt = _ask(
        archive,
        "How much have I spent on gas altogether?",
        [_make_spec(semantic="gas bill amount due")],
        _total_reply(every),
    )

    assert result.coverage is not None
    assert result.coverage.matched is None and result.coverage.basis is None
    assert "How many documents match in all is not known." in prompt
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] is None


def test_with_no_filter_the_keyword_matches_are_counted(
    archive: tuple[Any, Any],
) -> None:
    result, prompt = _ask(
        archive,
        "List every newsletter about parking",
        [
            _make_spec(semantic="parking newsletter"),
            _make_spec(mode="keyword", semantic=None, keywords=["parking"]),
        ],
        {"outcome": "answered", "answer": "These [x].", "citations": []},
    )

    assert result.coverage is not None
    # Every fifth of the 40 newsletters is about parking; no bill mentions it.
    assert (result.coverage.matched, result.coverage.basis) == (8, "keywords")
    assert "Documents matching the search terms: 8." in prompt


def test_a_lookup_keeps_its_total_however_many_documents_match(
    archive: tuple[Any, Any],
) -> None:
    newest = bill_id(GAS, 2025, 12)
    result, _prompt = _ask(
        archive,
        "What is on my latest gas bill?",
        [_make_spec(semantic="gas bill", correspondent=GAS.name)],
        _total_reply([newest]),
        order="newest",
        set_question=False,
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )

    assert result.coverage is not None
    assert result.coverage.matched == 36 and result.coverage.read < 36
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] == {"label": "Total"}
    assert result.answer_status == "direct"


def test_two_kinds_count_as_one_set(archive: tuple[Any, Any]) -> None:
    quarter = [
        bill_id(utility, 2025, m) for utility in (ELECTRIC, GAS) for m in (1, 2, 3)
    ]
    result, prompt = _ask(
        archive,
        "What did gas and electricity cost me in the first quarter of 2025?",
        [
            _year_spec(ELECTRIC, 2025, date_to="2025-03-31"),
            _year_spec(GAS, 2025, date_to="2025-03-31"),
        ],
        _total_reply(quarter),
        set_question=True,
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )

    assert result.coverage is not None
    assert result.coverage.matched == 6
    assert result.coverage.read == len(_whole_ids(prompt) & set(quarter)) < 6
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] is None


def test_a_set_question_in_another_language_drops_an_uncounted_total(
    archive: tuple[Any, Any],
) -> None:
    every = [bill_id(GAS, year, m) for year in (2023, 2024, 2025) for m in range(1, 13)]
    result, _prompt = _ask(
        archive,
        "Wie viel habe ich insgesamt für Gas bezahlt?",
        [_make_spec(semantic="Gasrechnung Betrag")],
        _total_reply(every),
        set_question=True,
    )

    assert result.coverage is not None and result.coverage.matched is None
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] is None
    assert result.answer_status == "partial"


def test_more_than_fifty_documents_read_can_cover_the_whole_set(
    archive: tuple[Any, Any],
) -> None:
    two_years = [
        bill_id(utility, year, m)
        for utility in UTILITIES
        for year in (2024, 2025)
        for m in range(1, 13)
    ]
    result, _prompt = _ask(
        archive,
        "List every bill from 2024 and 2025",
        [
            _make_spec(
                semantic="bill",
                document_type="Bill",
                date_from="2024-01-01",
                date_to="2025-12-31",
            )
        ],
        _total_reply(two_years[:50]),
        set_question=True,
        SEARCH_TOP_K=100,
        SEARCH_PER_SPEC_K=100,
        SEARCH_LOOKUP_CANDIDATES=100,
    )

    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (72, 72)
    assert result.answer_status == "direct"


def test_one_slot_goes_to_the_best_match_not_the_newest(
    archive: tuple[Any, Any],
) -> None:
    march = bill_id(GAS, 2024, 3)
    _result, prompt = _ask(
        archive,
        "When was my gas bill for March 2024 due?",
        [_make_spec(semantic="gas bill March 2024", correspondent=GAS.name)],
        {"outcome": "answered", "answer": "In March 2024.", "citations": [march]},
        order="newest",
        SEARCH_TOP_K=1,
        SEARCH_LOOKUP_CANDIDATES=1,
    )

    assert _read_ids(prompt) == {march}


def test_a_fully_read_date_range_is_complete(archive: tuple[Any, Any]) -> None:
    that_day = [bill_id(utility, 2024, 3) for utility in UTILITIES]
    result, _prompt = _ask(
        archive,
        "How much did everything from 5 March 2024 cost?",
        [_make_spec(semantic="bill", date_from="2024-03-05", date_to="2024-03-05")],
        _total_reply(that_day),
        set_question=True,
        SEARCH_TOP_K=10,
    )

    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (3, 3)
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] == {"label": "Total"}
    assert result.answer_status == "direct"


def test_a_keyword_in_a_date_range_is_counted_by_its_keyword(
    archive: tuple[Any, Any],
) -> None:
    gas_2024 = [bill_id(GAS, 2024, m) for m in range(1, 13)]
    result, _prompt = _ask(
        archive,
        "How much did gas cost me in 2024?",
        [
            _make_spec(
                mode="keyword",
                semantic=None,
                keywords=["gas"],
                date_from="2024-01-01",
                date_to="2024-12-31",
            )
        ],
        _total_reply(gas_2024),
        set_question=True,
        # More slots than matches: the spare ones must not go to other years.
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    assert result.coverage is not None
    # The twelve gas bills and three newsletters about gas from 2024, of the
    # 49 documents dated 2024.
    assert (result.coverage.matched, result.coverage.read) == (15, 15)
    assert result.coverage.basis == "keywords"
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] == {"label": "Total"}
    assert result.answer_status == "direct"


def test_a_kind_and_a_date_range_count_as_one_set(archive: tuple[Any, Any]) -> None:
    result, _prompt = _ask(
        archive,
        "What came from Calder Gas early in 2024, and on 5 March 2024?",
        [
            _year_spec(GAS, 2024, date_to="2024-03-31"),
            _make_spec(semantic="bill", date_from="2024-03-05", date_to="2024-03-05"),
        ],
        {"outcome": "answered", "answer": "These [x].", "citations": []},
        set_question=True,
    )

    assert result.coverage is not None
    # Three gas bills, plus the electricity and water bills of 5 March.
    assert result.coverage.matched == 5


def test_a_kind_and_a_keyword_in_a_date_range_count_as_one_set(
    archive: tuple[Any, Any],
) -> None:
    result, prompt = _ask(
        archive,
        "What did gas and water cost me in 2024?",
        [
            _year_spec(GAS, 2024),
            _make_spec(
                mode="keyword",
                semantic=None,
                keywords=["water"],
                date_from="2024-01-01",
                date_to="2024-12-31",
            ),
        ],
        {"outcome": "answered", "answer": "These [x].", "citations": []},
        set_question=True,
    )

    assert result.coverage is not None
    # Twelve gas bills, twelve water bills and three newsletters about water.
    assert result.coverage.matched == 27
    assert result.coverage.basis == "filters_and_keywords"
    assert "Documents matching the search: 27." in prompt


def test_a_semantic_search_with_stray_keywords_counts_by_its_date_range(
    archive: tuple[Any, Any],
) -> None:
    result, _prompt = _ask(
        archive,
        "How much did everything from 5 March 2024 cost?",
        [
            _make_spec(
                semantic="bill",
                keywords=["bill"],
                date_from="2024-03-05",
                date_to="2024-03-05",
            )
        ],
        {"outcome": "answered", "answer": "These [x].", "citations": []},
        set_question=True,
        SEARCH_TOP_K=10,
    )

    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (3, 3)


def test_a_kind_scoped_keyword_search_is_counted_by_its_kind(
    archive: tuple[Any, Any],
) -> None:
    result, _prompt = _ask(
        archive,
        "What did electricity cost me in 2025?",
        [
            _make_spec(
                mode="keyword",
                semantic=None,
                keywords=["electricity"],
                correspondent=ELECTRIC.name,
                date_from="2025-01-01",
                date_to="2025-12-31",
            )
        ],
        _total_reply([bill_id(ELECTRIC, 2025, m) for m in range(1, 13)]),
        set_question=True,
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (12, 12)
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] == {"label": "Total"}


def test_a_broad_keyword_search_that_brings_in_reads_joins_the_count(
    archive: tuple[Any, Any],
) -> None:
    gas = [bill_id(GAS, 2024, m) for m in range(1, 13)]
    water = [bill_id(WATER, y, m) for y in (2023, 2024, 2025) for m in range(1, 13)]
    result, prompt = _ask(
        archive,
        "What did gas and water cost me?",
        [
            _year_spec(GAS, 2024),
            _make_spec(mode="keyword", semantic=None, keywords=["water"]),
        ],
        _total_reply(gas + water),
        set_question=True,
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    assert _read_ids(prompt) & set(water), "the water search reached the writer"
    assert result.coverage is not None
    # The gas year, every water bill and the eight newsletters about water.
    assert result.coverage.matched == 12 + 36 + 8
    assert result.coverage.basis == "filters_and_keywords"
    assert result.answer_status == "partial"
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] is None


def test_a_broad_search_that_reads_an_out_of_year_bill_widens_the_count(
    archive: tuple[Any, Any],
) -> None:
    year_ids = [bill_id(ELECTRIC, 2025, m) for m in range(1, 13)]
    result, prompt = _ask(
        archive,
        "What did I pay for electricity in total in 2025?",
        [
            _year_spec(ELECTRIC, 2025),
            _make_spec(mode="keyword", semantic=None, keywords=["electricity", "2023"]),
        ],
        _total_reply(year_ids),
        set_question=True,
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
        # Past the year's twelve bills, short of everything the broad search
        # brings in.
        SEARCH_LOOKUP_READ_TOKENS=200,
    )

    assert _read_ids(prompt) - set(year_ids), "an out-of-year document was read"
    assert result.coverage is not None
    assert result.coverage.matched is not None and result.coverage.matched > 12
    assert result.answer_status == "partial"


def _recalled(
    archive: tuple[Any, Any], set_question: bool
) -> tuple[SearchResult, set[int]]:
    year_ids = [bill_id(ELECTRIC, 2025, m) for m in range(1, 13)]
    result, prompt = _ask(
        archive,
        "What did my electricity bills in 2025 come to?",
        [_year_spec(ELECTRIC, 2025)],
        _total_reply(year_ids),
        set_question=set_question,
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )
    return result, _read_ids(prompt) - set(year_ids)


def test_a_set_question_reads_nothing_the_recall_copy_brings_from_outside(
    archive: tuple[Any, Any],
) -> None:
    result, outside = _recalled(archive, set_question=True)

    assert outside == set()
    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (12, 12)
    assert {s.document_id for s in result.sources} <= {
        bill_id(ELECTRIC, 2025, m) for m in range(1, 13)
    }


def test_a_lookup_keeps_what_the_recall_copy_brings(archive: tuple[Any, Any]) -> None:
    _result, outside = _recalled(archive, set_question=False)

    assert outside, "documents outside the year still reach the writer"


def _with_water_brought_in(
    archive: tuple[Any, Any],
    bills: list[int],
    spec: dict[str, object],
    **overrides: Any,
) -> tuple[SearchResult, str, list[RecordingLLM]]:
    """Ask for the bills' total with a broad search that brings in water
    bills, which are outside the set. Returns the result, the answer step's
    prompt and the scripted model."""
    recorder: list[RecordingLLM] = []
    result, prompt = _ask(
        archive,
        "What did my electricity bills come to?",
        [spec, _make_spec(semantic="water bill")],
        _total_reply(bills),
        set_question=True,
        recorder=recorder,
        **overrides,
    )
    return result, prompt, recorder


YEAR_2025 = [bill_id(ELECTRIC, 2025, m) for m in range(1, 13)]
WATER_BILLS = {bill_id(WATER, y, m) for y in (2023, 2024, 2025) for m in range(1, 13)}


def test_a_set_question_reads_and_lists_only_its_set_whatever_else_is_found(
    archive: tuple[Any, Any],
) -> None:
    every = [bill_id(ELECTRIC, y, m) for y in (2023, 2024, 2025) for m in range(1, 13)]
    result, prompt, recorder = _with_water_brought_in(
        archive,
        every,
        _make_spec(semantic="electricity bill", correspondent=ELECTRIC.name),
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )

    retrieve = next(p for p in result.stats.trace.phases if p.phase == "retrieve")
    found = {chunk["document_id"] for chunk in retrieve.detail["chunks"]}  # type: ignore[union-attr]
    assert found & WATER_BILLS, "the broad search found water bills"
    read = _read_ids(prompt)
    assert read and read <= set(every)
    assert _noted_ids(prompt) <= set(every)
    assert result.coverage is not None and result.coverage.matched == 36


def test_no_document_of_the_set_is_left_out_so_the_total_stands(
    archive: tuple[Any, Any],
) -> None:
    result, prompt, _recorder = _with_water_brought_in(
        archive, YEAR_2025, _year_spec(ELECTRIC, 2025)
    )

    assert _read_ids(prompt) == set(YEAR_2025)
    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (12, 12)
    assert result.answer_status == "direct"
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] == {"label": "Total"}


def test_a_refinement_reads_nothing_from_outside_the_set(
    archive: tuple[Any, Any],
) -> None:
    result, prompt = _ask(
        archive,
        "What did my electricity bills in 2025 come to?",
        [_year_spec(ELECTRIC, 2025)],
        _total_reply(YEAR_2025),
        set_question=True,
        replies=[{"outcome": "needs_more", "adjustment": "older bills"}],
        replan=[_make_spec(semantic="water bill")],
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    assert result.stats.refined
    assert _read_ids(prompt) == set(YEAR_2025)
    assert {source.document_id for source in result.sources} <= set(YEAR_2025)
    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (12, 12)


def test_a_document_found_earlier_is_read_once_the_set_takes_it_in(
    archive: tuple[Any, Any],
) -> None:
    water_2024 = {bill_id(WATER, 2024, m) for m in range(1, 13)}
    recorder: list[RecordingLLM] = []
    result, prompt = _ask(
        archive,
        "What did electricity in 2025 and water in 2024 cost me?",
        [_year_spec(ELECTRIC, 2025), _make_spec(semantic="water bill 2024")],
        _total_reply(YEAR_2025),
        set_question=True,
        replies=[{"outcome": "needs_more", "adjustment": "the water bills"}],
        replan=[_year_spec(ELECTRIC, 2025), _year_spec(WATER, 2024)],
        recorder=recorder,
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    retrieve = next(p for p in result.stats.trace.phases if p.phase == "retrieve")
    found = {chunk["document_id"] for chunk in retrieve.detail["chunks"]}  # type: ignore[union-attr]
    first_found = found & water_2024
    assert first_found, "the first pass found some of 2024's water bills"
    assert not first_found & _read_ids(recorder[0].synthesiser_prompts[0])
    assert first_found <= _read_ids(prompt)


def test_a_store_error_in_the_fill_keeps_the_reading_and_claims_no_total(
    archive: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object, **_kwargs: object) -> object:
        raise StoreError("newest_document_chunks query failed")

    gas = frozenset(
        bill_id(GAS, y, m) for y in (2023, 2024, 2025) for m in range(1, 13)
    )
    # The set counted is the gas bills, none of which the search finds, so
    # its newest are to be read, and reading them fails.
    monkeypatch.setattr(archive[1], "newest_document_chunks", broken)
    monkeypatch.setattr(archive[1], "matching_document_ids", lambda _filters: gas)
    every = [bill_id(ELECTRIC, y, m) for y in (2023, 2024, 2025) for m in range(1, 13)]
    result, prompt, _recorder = _with_water_brought_in(
        archive,
        every,
        _make_spec(semantic="electricity bill", correspondent=ELECTRIC.name),
    )

    assert _read_ids(prompt), "the reading still reaches the writer"
    assert not _read_ids(prompt) & gas
    assert result.coverage is not None and result.coverage.matched is None
    assert result.answer_status == "partial"


def test_keyword_sets_joined_by_a_broad_keyword_search_stay_keywords(
    archive: tuple[Any, Any],
) -> None:
    result, _prompt = _ask(
        archive,
        "What did gas in 2024 and water cost me?",
        [
            _make_spec(
                mode="keyword",
                semantic=None,
                keywords=["gas"],
                date_from="2024-01-01",
                date_to="2024-12-31",
            ),
            _make_spec(mode="keyword", semantic=None, keywords=["water"]),
        ],
        {"outcome": "answered", "answer": "These [x].", "citations": []},
        set_question=True,
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    assert result.coverage is not None
    assert result.coverage.matched is not None and result.coverage.matched > 15
    assert result.coverage.basis == "keywords"


def test_a_set_dropped_by_a_store_error_stays_dropped_after_a_re_plan(
    archive: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object, **_kwargs: object) -> object:
        raise StoreError("keyword_document_ids query failed")

    # The broad "water" search reads outside the set, and checking it fails.
    monkeypatch.setattr(archive[1], "keyword_document_ids", broken)
    result, prompt = _ask(
        archive,
        "What did all my electricity bills from 2023 to 2025 come to?",
        [
            _make_spec(semantic="electricity bill", correspondent=ELECTRIC.name),
            _make_spec(mode="keyword", semantic=None, keywords=["water"]),
        ],
        _total_reply(YEAR_2025),
        set_question=True,
        replies=[{"outcome": "needs_more", "adjustment": "the 2025 bills"}],
        # Narrower than the question: every one of its bills can be read.
        replan=[_year_spec(ELECTRIC, 2025)],
        # Room for all 36 bills and the water documents beside them.
        SEARCH_TOP_K=50,
        SEARCH_PER_SPEC_K=50,
    )

    assert result.stats.refined
    assert result.coverage is not None and result.coverage.matched is None
    assert result.answer_status == "partial"
    assert all(block.get("total") is None for block in result.blocks)


def _refined_into_a_set(
    archive: tuple[Any, Any],
) -> tuple[SearchResult, str]:
    """A set question whose first pass finds no set and whose re-plan names
    the electricity bills."""
    every = [bill_id(ELECTRIC, y, m) for y in (2023, 2024, 2025) for m in range(1, 13)]
    return _ask(
        archive,
        "What did all my electricity bills come to?",
        [_make_spec(semantic="water bill")],
        _total_reply(every),
        set_question=True,
        replies=[{"outcome": "needs_more", "adjustment": "the electricity bills"}],
        replan=[_make_spec(semantic="electricity bill", correspondent=ELECTRIC.name)],
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )


def test_the_refinement_s_fill_reads_only_the_set_it_named(
    archive: tuple[Any, Any],
) -> None:
    result, prompt = _refined_into_a_set(archive)

    every = {bill_id(ELECTRIC, y, m) for y in (2023, 2024, 2025) for m in range(1, 13)}
    assert result.stats.refined
    assert _read_ids(prompt) and _read_ids(prompt) <= every
    assert not (_read_ids(prompt) | _noted_ids(prompt)) & WATER_BILLS


def test_the_refinement_s_sources_are_what_it_read(archive: tuple[Any, Any]) -> None:
    result, prompt = _refined_into_a_set(archive)

    assert result.sources
    assert {source.document_id for source in result.sources} <= _read_ids(prompt)


def _count_fails_on_call(
    archive: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch, failing_call: int
) -> None:
    real = archive[1].matching_document_ids
    calls = 0

    def flaky(filter_sets: Any) -> frozenset[int]:
        nonlocal calls
        calls += 1
        if calls == failing_call:
            raise StoreError("matching_document_ids query failed")
        return real(filter_sets)

    monkeypatch.setattr(archive[1], "matching_document_ids", flaky)


def test_a_failed_first_count_is_not_replaced_by_a_narrower_re_plan(
    archive: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _count_fails_on_call(archive, monkeypatch, 1)
    result, _prompt = _ask(
        archive,
        "What did all my electricity bills from 2023 to 2025 come to?",
        [
            _make_spec(
                semantic="electricity bill",
                correspondent=ELECTRIC.name,
                date_from="2023-01-01",
                date_to="2025-12-31",
            )
        ],
        _total_reply(YEAR_2025),
        set_question=True,
        replies=[{"outcome": "needs_more", "adjustment": "the 2025 bills"}],
        replan=[_year_spec(ELECTRIC, 2025)],
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    assert result.stats.refined
    assert result.coverage is not None and result.coverage.matched is None
    assert result.answer_status == "partial"
    assert all(block.get("total") is None for block in result.blocks)


def test_a_failed_re_plan_count_does_not_keep_the_first_set_as_whole(
    archive: tuple[Any, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    _count_fails_on_call(archive, monkeypatch, 2)
    gas_2025 = [bill_id(GAS, 2025, m) for m in range(1, 13)]
    result, _prompt = _ask(
        archive,
        "What did electricity and gas cost me in 2025?",
        [_year_spec(ELECTRIC, 2025)],
        _total_reply(YEAR_2025 + gas_2025),
        set_question=True,
        replies=[{"outcome": "needs_more", "adjustment": "the gas bills"}],
        replan=[_year_spec(GAS, 2025)],
        SEARCH_TOP_K=30,
        SEARCH_PER_SPEC_K=30,
    )

    assert result.stats.refined
    assert result.coverage is not None and result.coverage.matched is None
    assert result.answer_status == "partial"
    assert all(block.get("total") is None for block in result.blocks)


WATER_Q1_2024 = [bill_id(WATER, 2024, m) for m in (1, 2, 3)]


def _partial_with_no_total(result: SearchResult) -> None:
    assert result.answer_status == "partial"
    assert all(block.get("total") is None for block in result.blocks)


def test_an_uncounted_set_question_is_not_made_whole_by_a_narrower_re_plan(
    archive: tuple[Any, Any],
) -> None:
    result, _prompt = _ask(
        archive,
        "What have I paid for water altogether?",
        [_make_spec(semantic="water bill")],
        _total_reply(WATER_Q1_2024),
        set_question=True,
        replies=[{"outcome": "needs_more", "adjustment": "the water bills"}],
        replan=[_year_spec(WATER, 2024, date_to="2024-03-31")],
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    assert result.stats.refined
    _partial_with_no_total(result)


def test_a_broadened_set_question_is_not_made_whole_by_a_narrower_re_plan(
    archive: tuple[Any, Any],
) -> None:
    result, _prompt = _ask(
        archive,
        "What have I paid for water altogether?",
        # Nothing is dated 2031, so retrieval drops the filters.
        [_year_spec(WATER, 2031)],
        _total_reply(WATER_Q1_2024),
        set_question=True,
        replies=[{"outcome": "needs_more", "adjustment": "the water bills"}],
        replan=[_year_spec(WATER, 2024, date_to="2024-03-31")],
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    assert result.stats.refined
    _partial_with_no_total(result)


def test_the_word_list_overrules_a_planner_that_calls_a_total_a_lookup(
    archive: tuple[Any, Any],
) -> None:
    water_2024 = [bill_id(WATER, 2024, m) for m in range(1, 13)]
    result, _prompt = _ask(
        archive,
        "What did I pay for water in total in 2024?",
        [_year_spec(WATER, 2024)],
        _total_reply(water_2024),
        set_question=False,
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )

    _partial_with_no_total(result)


def test_how_much_did_i_pay_is_a_set_question_without_the_planner_s_flag(
    archive: tuple[Any, Any],
) -> None:
    water_2024 = [bill_id(WATER, 2024, m) for m in range(1, 13)]
    result, _prompt = _ask(
        archive,
        "How much did I pay for water in 2024?",
        [_year_spec(WATER, 2024)],
        _total_reply(water_2024),
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )

    _partial_with_no_total(result)


def test_a_total_over_several_documents_makes_it_a_set_question(
    archive: tuple[Any, Any],
) -> None:
    water_2024 = [bill_id(WATER, 2024, m) for m in range(1, 13)]
    result, _prompt = _ask(
        archive,
        "Water bills 2024",
        [_year_spec(WATER, 2024)],
        _total_reply(water_2024),
        set_question=False,
        SEARCH_LOOKUP_READ_TOKENS=TIGHT,
    )

    _partial_with_no_total(result)


def test_a_follow_up_never_builds_on_an_earlier_total(
    archive: tuple[Any, Any],
) -> None:
    first_half = [bill_id(WATER, 2024, m) for m in range(1, 7)]
    result, _prompt = _ask(
        archive,
        "and add the second quarter to that figure",
        [_year_spec(WATER, 2024, date_to="2024-06-30")],
        _total_reply(first_half),
        set_question=True,
        history=(("What did water cost in Q1 2024?", "You paid 150.00 in total."),),
        SEARCH_TOP_K=10,
    )

    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (6, 6)
    _partial_with_no_total(result)


def test_a_lookup_with_two_sources_keeps_its_fact(archive: tuple[Any, Any]) -> None:
    latest = [bill_id(ELECTRIC, 2025, 12), bill_id(ELECTRIC, 2025, 11)]
    result, _prompt = _ask(
        archive,
        "When does my next electricity bill arrive?",
        [_make_spec(semantic="electricity bill", correspondent=ELECTRIC.name)],
        {
            "outcome": "answered",
            "answer": "On the 5th, as every month.",
            "citations": latest,
            "answer_status": "direct",
            "blocks": [
                {
                    "type": "facts",
                    "title": "",
                    "items": [
                        {
                            "label": "Arrives on",
                            "value": "the 5th of each month",
                            "aggregate": False,
                            "cite": latest,
                        }
                    ],
                }
            ],
        },
        order="newest",
        set_question=False,
    )

    assert [block["type"] for block in result.blocks] == ["facts"]
    assert result.answer_status == "direct"


def test_a_total_citing_a_document_outside_the_set_is_not_complete(
    archive: tuple[Any, Any],
) -> None:
    water_2024 = [bill_id(WATER, 2024, m) for m in range(1, 13)]
    result, _prompt = _ask(
        archive,
        "Water bills 2024",
        [_year_spec(WATER, 2024)],
        # The total takes in a 2023 bill as well.
        _total_reply([*water_2024, bill_id(WATER, 2023, 12)]),
        set_question=False,
        SEARCH_TOP_K=20,
        SEARCH_PER_SPEC_K=20,
    )

    _partial_with_no_total(result)


def test_a_set_of_long_documents_that_fits_is_read_whole(
    archive: tuple[Any, Any],
) -> None:
    quarter = [bill_id(GAS, 2024, m) for m in (1, 2, 3)]
    result, prompt = _ask(
        archive,
        "What did gas cost me in the first quarter of 2024?",
        [_year_spec(GAS, 2024, date_to="2024-03-31")],
        _total_reply(quarter),
        set_question=True,
    )

    # Every page of all three bills fits in what the answer step reads; the
    # other gas bills, listed by their notes after it, are not counted.
    read = re.search(r"<<<DATA (\S+)>>>(.*?)<<<END DATA \1>>>", prompt, re.S)
    assert read is not None
    assert read.group(2).count("meter readings, page") == 3 * (GAS_PAGES - 1)
    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (3, 3)
    table = next(block for block in result.blocks if block["type"] == "table")
    assert table["total"] == {"label": "Total"}
    assert result.answer_status == "direct"


def test_a_total_the_answer_calls_partial_is_not_shown_though_the_set_was_read(
    archive: tuple[Any, Any],
) -> None:
    quarter = [bill_id(GAS, 2024, m) for m in (1, 2, 3)]
    reply = {**_total_reply(quarter[:2]), "answer_status": "partial"}

    result, _prompt = _ask(
        archive,
        "What did the gas bills come to in the first quarter of 2024?",
        [_year_spec(GAS, 2024, date_to="2024-03-31")],
        reply,
    )

    assert result.coverage is not None
    assert (result.coverage.matched, result.coverage.read) == (3, 3)
    wire = to_search_response(result)
    _partial_with_no_total(result)
    assert not any(block.get("aggregate") for block in wire.blocks)
    assert wire.status_reason == "only 2 of 3 matching documents counted"
