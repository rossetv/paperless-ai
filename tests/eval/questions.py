"""The labelled questions: what is asked, what must be found and what must be said."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

Status = Literal["direct", "partial", "not_found"]


@dataclass(frozen=True)
class Question:
    name: str
    query: str
    expected_ids: tuple[int, ...]
    expected_status: Status
    expected_phrase: str
    # What the scripted planner and synthesiser reply for this question.
    semantic: str
    answer: str
    citations: tuple[int, ...]
    keywords: tuple[str, ...] = ()
    date_from: str | None = None
    date_to: str | None = None
    history: tuple[tuple[str, str], ...] = ()
    standalone_query: str | None = None
    document_ids: tuple[int, ...] = ()
    # Retrieval is judged on this text when it differs from the typed query.
    retrieval_query: str | None = None
    # Retrieval must return exactly the expected ids, not merely include them.
    exact_retrieval: bool = False
    synth_prompt_has: tuple[str, ...] = ()
    synth_prompt_lacks: tuple[str, ...] = ()
    planner_prompt_has: tuple[str, ...] = ()
    status_reply: Status | None = field(default=None)


QUESTIONS: tuple[Question, ...] = (
    Question(
        name="direct-warranty",
        query="when does my boiler warranty expire?",
        expected_ids=(1,),
        expected_status="direct",
        expected_phrase="March 2028",
        semantic="boiler warranty expiry",
        answer="Your boiler warranty is valid until March 2028 [1].",
        citations=(1,),
    ),
    Question(
        name="any-word-natural-language",
        query="when does the warranty on my heating boiler run out",
        expected_ids=(1,),
        expected_status="direct",
        expected_phrase="March 2028",
        semantic="boiler warranty end date",
        keywords=("warranty", "boiler"),
        answer="The warranty runs until March 2028 [1].",
        citations=(1,),
    ),
    Question(
        name="bank-balance",
        query="what was my closing balance on the current account in February?",
        expected_ids=(5,),
        expected_status="direct",
        expected_phrase="1,388.55",
        semantic="current account statement closing balance february 2024",
        answer="The closing balance was 1,388.55 pounds [5].",
        citations=(5,),
    ),
    Question(
        name="insurance-excess",
        query="how much is the excess on my home insurance?",
        expected_ids=(7,),
        expected_status="direct",
        expected_phrase="250",
        semantic="home insurance excess",
        answer="The excess is 250 pounds [7].",
        citations=(7,),
    ),
    Question(
        name="relative-date-bills",
        query="how much was my electricity bill last month?",
        expected_ids=(3,),
        expected_status="direct",
        expected_phrase="88.40",
        semantic="electricity bill total",
        # The planner resolves "last month" to a partial date; the answer step
        # also needs today's date to read relative words itself.
        date_from="2024-03",
        date_to="2024-03",
        retrieval_query="electricity invoice March 2024 total due",
        answer="The March 2024 electricity bill was 88.40 pounds [3].",
        citations=(3,),
        synth_prompt_has=("88.40",),
        synth_prompt_lacks=("79.15",),
    ),
    Question(
        name="not-found",
        query="what is the serial number of my washing machine?",
        expected_ids=(),
        expected_status="not_found",
        expected_phrase="could not find",
        semantic="washing machine serial number",
        answer="I could not find a washing machine serial number in your documents.",
        citations=(),
        status_reply="not_found",
    ),
    Question(
        name="follow-up",
        query="and for April?",
        expected_ids=(4,),
        expected_status="direct",
        expected_phrase="79.15",
        history=(
            (
                "how much was my electricity bill in March 2024?",
                "It was 88.40 pounds [3].",
            ),
        ),
        standalone_query="How much was my electricity bill in April 2024?",
        semantic="electricity bill April 2024 total",
        retrieval_query="How much was my electricity bill in April 2024?",
        answer="The April 2024 bill was 79.15 pounds [4].",
        citations=(4,),
        planner_prompt_has=("March 2024",),
        synth_prompt_has=("March 2024",),
    ),
    Question(
        name="single-document",
        query="what band is this?",
        expected_ids=(9,),
        expected_status="direct",
        expected_phrase="band D",
        document_ids=(9,),
        semantic="council tax band",
        retrieval_query="what band is this?",
        exact_retrieval=True,
        answer="It is council tax band D [9].",
        citations=(9,),
    ),
    Question(
        name="partial-answer",
        query="what is the premium and the cover limit on my car insurance?",
        expected_ids=(8,),
        expected_status="partial",
        expected_phrase="512.00",
        semantic="car insurance premium cover limit",
        answer="The premium is 512.00 pounds [8]; the cover limit is not stated.",
        citations=(8,),
        status_reply="partial",
    ),
)
