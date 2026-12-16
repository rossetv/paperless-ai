"""Tests for the planner's set-reading fields: intent, criteria, fields, measure, group_by.

Each field is read on its own and a bad one falls back to its default, so a
half-wrong reply still plans and a lookup plans exactly as it did before.
"""

from __future__ import annotations

import json

import pytest

from search.facts import FactField
from search.models import RetrievalPlan
from tests.eval.set_questions import (
    FIELDS,
    LOOKUP_QUESTIONS,
    SET_QUESTIONS,
    LookupQuestion,
    SetQuestion,
)
from tests.helpers.factories import make_search_settings
from tests.helpers.llm import _make_spec, planner_response_json
from tests.unit.search.conftest import build_planner

_AMOUNT = {"name": "amount", "kind": "money", "description": "the amount due"}
_SENDER = {"name": "shop", "kind": "text", "description": "the shop's name"}


def _plan(**keys: object) -> RetrievalPlan:
    reply = json.loads(planner_response_json(specs=[_make_spec(semantic="gas bill")]))
    reply.update(keys)
    plan = build_planner(make_search_settings(), json.dumps(reply)).plan("q")
    assert isinstance(plan, RetrievalPlan)
    return plan


def _lookup_defaults(plan: RetrievalPlan) -> None:
    assert (plan.intent, plan.criteria, plan.fields, plan.measure, plan.group_by) == (
        "lookup",
        "",
        (),
        "",
        "",
    )


def test_a_set_plan_carries_its_intent_criteria_fields_measure_and_group() -> None:
    plan = _plan(
        intent="trend",
        criteria="A gas bill issued in 2025",
        fields=[_AMOUNT],
        measure="amount",
        group_by="month",
    )

    assert plan.intent == "trend"
    assert plan.criteria == "A gas bill issued in 2025"
    assert plan.fields == (FactField("amount", "money", "the amount due"),)
    assert plan.measure == "amount"
    assert plan.group_by == "month"
    assert plan.specs[0].semantic == "gas bill"


def test_a_reply_without_the_set_keys_plans_the_same_as_before() -> None:
    reply = planner_response_json(specs=[_make_spec(semantic="gas bill")])
    plan = build_planner(make_search_settings(), reply).plan("q")

    assert plan == _plan()
    assert isinstance(plan, RetrievalPlan)
    _lookup_defaults(plan)


@pytest.mark.parametrize("intent", ["lookup", "sum", None, 3])
def test_a_lookup_or_unknown_intent_drops_every_set_field(intent: object) -> None:
    plan = _plan(
        intent=intent,
        criteria="A gas bill",
        fields=[_AMOUNT],
        measure="amount",
        group_by="year",
    )

    _lookup_defaults(plan)
    assert plan.specs[0].semantic == "gas bill"


def test_a_bad_field_is_dropped_alone() -> None:
    plan = _plan(
        intent="list",
        fields=[
            {"name": "Bad Name", "kind": "money", "description": "x"},
            {"name": "when", "kind": "colour", "description": "x"},
            "amount",
            _AMOUNT,
            {**_AMOUNT, "description": "a second amount"},
            {"name": "due", "kind": "date"},
        ],
    )

    assert [(f.name, f.kind) for f in plan.fields] == [
        ("amount", "money"),
        ("due", "date"),
    ]
    assert plan.fields[0].description == "the amount due"
    assert plan.fields[1].description == ""


def test_fields_stop_at_four() -> None:
    fields = [{"name": f"v{i}", "kind": "number", "description": ""} for i in range(6)]

    plan = _plan(intent="list", fields=fields)

    assert [f.name for f in plan.fields] == ["v0", "v1", "v2", "v3"]


def test_long_criteria_and_descriptions_are_cut() -> None:
    plan = _plan(
        intent="list",
        criteria="c" * 500,
        fields=[{**_AMOUNT, "description": "d" * 500}],
    )

    assert len(plan.criteria) == 300
    assert len(plan.fields[0].description) == 200


@pytest.mark.parametrize("measure", ["shop", "missing", ""])
def test_a_total_without_a_numeric_measure_becomes_a_count(measure: str) -> None:
    plan = _plan(intent="total", fields=[_AMOUNT, _SENDER], measure=measure)

    assert plan.intent == "count"
    assert plan.measure == ""
    assert len(plan.fields) == 2


def test_an_intent_that_adds_nothing_up_needs_no_measure() -> None:
    plan = _plan(intent="latest", fields=[_AMOUNT], measure="")

    assert plan.intent == "latest"


@pytest.mark.parametrize(
    ("group_by", "kept"),
    [("sender", "sender"), ("shop", "shop"), ("amount", ""), ("week", "")],
)
def test_group_by_is_a_fixed_word_or_a_text_field(group_by: str, kept: str) -> None:
    plan = _plan(
        intent="compare", fields=[_AMOUNT, _SENDER], measure="amount", group_by=group_by
    )

    assert plan.group_by == kept
    assert plan.intent == "compare"


def test_wrongly_typed_set_keys_fall_back_without_breaking_the_plan() -> None:
    plan = _plan(
        intent="count",
        criteria=["a", "list"],
        fields="amount",
        measure={"name": "amount"},
        group_by=7,
    )

    assert (plan.intent, plan.criteria, plan.fields, plan.measure, plan.group_by) == (
        "count",
        "",
        (),
        "",
        "",
    )
    assert plan.specs[0].semantic == "gas bill"


@pytest.mark.parametrize("question", SET_QUESTIONS, ids=lambda q: q.name)
def test_each_eval_set_plan_parses_as_scripted(question: SetQuestion) -> None:
    reply = question.plan_json
    plan = build_planner(make_search_settings(), reply).plan(question.query)

    assert isinstance(plan, RetrievalPlan)
    assert plan.intent == question.intent
    assert plan.criteria == question.criteria
    assert [f.name for f in plan.fields] == [
        FIELDS[key]["name"] for key in question.fields
    ]
    assert plan.measure == question.measure
    assert plan.group_by == question.group_by


@pytest.mark.parametrize("question", LOOKUP_QUESTIONS, ids=lambda q: q.name)
def test_each_eval_lookup_plan_parses_as_a_lookup(question: LookupQuestion) -> None:
    reply = question.plan_json
    plan = build_planner(make_search_settings(), reply).plan(question.query)

    assert isinstance(plan, RetrievalPlan)
    _lookup_defaults(plan)
