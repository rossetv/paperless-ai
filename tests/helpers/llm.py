"""LLM-mocking helpers for the search-pipeline tests.

The LLM stages are tested by patching each instance's ``_create_completion``
with :meth:`ScriptedLLMClient.route`, which returns canned JSON payloads.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import openai


def make_api_error(message: str = "server error") -> openai.APIError:
    """Return a bare ``openai.APIError``, the base of the openai error tree."""
    return openai.APIError(message=message, request=MagicMock(), body=None)


def make_internal_server_error() -> openai.InternalServerError:
    """Return a retryable 5xx ``openai.InternalServerError`` for tests."""
    response = MagicMock()
    response.status_code = 500
    response.headers = {}
    return openai.InternalServerError(message="boom", response=response, body=None)


def make_authentication_error() -> openai.AuthenticationError:
    """Return a non-retryable 401 ``openai.AuthenticationError`` (a bad API key)."""
    response = MagicMock()
    response.status_code = 401
    response.headers = {}
    return openai.AuthenticationError(
        message="Incorrect API key provided", response=response, body=None
    )


def make_chat_completion(content: str | None) -> MagicMock:
    """Wrap *content* in an OpenAI-shaped chat-completion object.

    ``usage`` is ``None`` so token telemetry records zeros instead of summing
    auto-created MagicMocks; a test that needs token counts sets it itself.
    """
    choice = MagicMock()
    choice.message.content = content
    completion = MagicMock()
    completion.choices = [choice]
    completion.usage = None
    return completion


def _make_spec(
    *,
    mode: str = "semantic",
    semantic: str | None = "boiler warranty",
    keywords: list[str] | None = None,
    correspondent: str | None = None,
    document_type: str | None = None,
    tags: list[str] | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    rationale: str = "test spec",
) -> dict[str, object]:
    """Build one planner spec dict for :func:`planner_response_json`."""
    return {
        "mode": mode,
        "semantic": semantic,
        "keywords": keywords or [],
        "filter_guess": {
            "correspondent": correspondent,
            "document_type": document_type,
            "tags": tags or [],
            "date_from": date_from,
            "date_to": date_to,
        },
        "rationale": rationale,
    }


def planner_response_json(
    specs: list[dict[str, object]] | None = None,
    clarify_reason: str | None = None,
) -> str:
    """Return a well-formed planner JSON response string.

    *specs* defaults to one broad semantic spec. Pass ``specs=[]`` with a
    *clarify_reason* to model a clarify-only response.
    """
    if specs is None:
        specs = [_make_spec()]
    clarify: dict[str, str] | None = (
        {"reason": clarify_reason} if clarify_reason is not None else None
    )
    return json.dumps({"specs": specs, "clarify": clarify})


def answered_response_json(answer: str, citations: list[int]) -> str:
    """Return a well-formed ``Answered`` synthesiser JSON response."""
    return json.dumps({"outcome": "answered", "answer": answer, "citations": citations})


def needs_more_response_json(adjustment: str) -> str:
    """Return a well-formed ``NeedsMore`` synthesiser JSON response."""
    return json.dumps({"outcome": "needs_more", "adjustment": adjustment})


def judge_response_json(
    relevant_document_ids: list[int] | None = None,
    dropped_document_ids: list[int] | None = None,
    *,
    verdicts: list[dict[str, object]] | None = None,
    kept_score: float = 0.9,
    dropped_score: float = 0.1,
) -> str:
    """Return a well-formed relevance-judge JSON response.

    Pass *verdicts* to emit verdict dicts verbatim (omit ``score`` to exercise
    the judge's missing-score default). Otherwise each id in
    *relevant_document_ids* becomes a kept verdict scored *kept_score* and each
    id in *dropped_document_ids* an explicit drop scored *dropped_score*.
    """
    if verdicts is not None:
        return json.dumps({"verdicts": verdicts})
    built = [
        {"document_id": doc_id, "keep": True, "reason": "", "score": kept_score}
        for doc_id in (relevant_document_ids or [])
    ]
    if dropped_document_ids:
        built += [
            {
                "document_id": doc_id,
                "keep": False,
                "reason": "not relevant",
                "score": dropped_score,
            }
            for doc_id in dropped_document_ids
        ]
    return json.dumps({"verdicts": built})


def fact_reader_response_json(documents: list[dict[str, Any]]) -> str:
    """Return a fact-reader reply over *documents*.

    Each document is ``{"document_id", "kind", "amounts"}`` with ``issuer``,
    ``issued``, ``period_from`` and ``period_to`` optional; each amount is
    ``{"label", "value", "quote"}`` with ``currency`` optional.
    """
    return json.dumps(
        {
            "documents": [
                {
                    "kind": "other",
                    "issuer": "",
                    "issued": "",
                    "period_from": "",
                    "period_to": "",
                    **d,
                    "amounts": [
                        {"currency": "", "unit": "", **a} for a in d.get("amounts", [])
                    ],
                }
                for d in documents
            ]
        }
    )


def note_writer_response_json(notes: list[dict[str, Any]]) -> str:
    """Return a note-writer reply over *notes*.

    Each note is ``{"document_id"}`` with ``kind``, ``issuer``, ``issued``,
    ``period_from``, ``period_to``, ``references``, ``contents`` and
    ``amounts`` optional; each amount is ``{"label", "value", "quote"}`` with
    ``currency`` optional.
    """
    return json.dumps(
        {
            "notes": [
                {
                    "kind": "other",
                    "issuer": "",
                    "issued": "",
                    "period_from": "",
                    "period_to": "",
                    "references": [],
                    "contents": "",
                    **n,
                    "amounts": [
                        {"currency": "", "unit": "", **a} for a in n.get("amounts", [])
                    ],
                }
                for n in notes
            ]
        }
    )


def scan_response_json(
    scores: dict[int, float], quotes: dict[int, str] | None = None
) -> str:
    """Return a candidate scanner's reply: ``{document_id: score}``, each with
    its quote from *quotes* (``""`` when not given)."""
    quotes = quotes or {}
    return json.dumps(
        {
            "candidates": [
                {"document_id": i, "score": score, "quote": quotes.get(i, "")}
                for i, score in scores.items()
            ]
        }
    )


def membership_response_json(
    excluded: list[int] | tuple[int, ...] = (),
    *,
    subject: str = "",
    amounts: dict[str, dict[str, list[str]]] | None = None,
    dates: dict[str, str] | None = None,
) -> str:
    """Return a set membership judge's reply: the documents left out, what
    the question counts, the amount labels that fill each field by kind
    (``{field: {kind: labels}}``) and the date that fills each date field."""
    return json.dumps(
        {
            "subject": subject,
            "excluded": list(excluded),
            "amounts": [
                {"field": name, "kind": kind, "labels": labels}
                for name, by_kind in (amounts or {}).items()
                for kind, labels in by_kind.items()
            ],
            "dates": [
                {"field": name, "source": source}
                for name, source in (dates or {}).items()
            ],
        }
    )


def set_answer_response_json(
    answer: str, citations: list[int] | None = None, answer_status: str = "direct"
) -> str:
    """Return a set-answer writer reply."""
    return json.dumps(
        {"answer": answer, "citations": citations or [], "answer_status": answer_status}
    )


def _text_of(content: object) -> str:
    """A message's text, whether one string or a list of text parts."""
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content)
    return str(content)


def _scripted(reply: str | Callable[[str], str] | None, stage: str, user: str) -> str:
    if reply is None:
        raise AssertionError(f"{stage} call made but no reply was scripted for it")
    return reply if isinstance(reply, str) else reply(user)


class ScriptedLLMClient:
    """A scripted ``_create_completion`` shared by every LLM stage.

    :meth:`route` tells the stages apart by their system prompt (a re-plan by
    the ``"This is a RE-PLAN."`` marker in its user message) and counts calls
    per stage so a test can assert the exact LLM-call budget.

    The *n*-th synthesiser call returns the *n*-th response; once they run out
    the last one is reused, so an over-eager loop shows up in the counts rather
    than crashing. A re-plan reuses *planner_response* unless *replan_response*
    is given.

    *fact_reader_response* answers the document fact reader, the stronger
    second read included: a fixed reply, or a function of the user message
    (one call reads one pack of documents). *membership_response* answers the
    set membership judge the same way. *set_answer_response* answers the
    set-answer writer. *note_writer_response* answers the document note
    writer and *scan_response* the candidate scanner, each a fixed reply or a
    function of the user message.
    """

    def __init__(
        self,
        planner_response: str,
        synthesiser_responses: list[str],
        judge_response: str | None = None,
        replan_response: str | None = None,
        fact_reader_response: str | Callable[[str], str] | None = None,
        set_answer_response: str | None = None,
        membership_response: str | Callable[[str], str] | None = None,
        note_writer_response: str | Callable[[str], str] | None = None,
        scan_response: str | Callable[[str], str] | None = None,
    ) -> None:
        self._planner_response = planner_response
        self._synthesiser_responses = synthesiser_responses
        self._judge_response = judge_response
        self._replan_response = replan_response
        self.planner_calls = 0
        self.replan_calls = 0
        self.synthesiser_calls = 0
        self.judge_calls = 0
        self._fact_reader_response = fact_reader_response
        self._set_answer_response = set_answer_response
        self.fact_reader_calls = 0
        self.set_answer_calls = 0
        self._membership_response = membership_response
        self.membership_calls = 0
        self._note_writer_response = note_writer_response
        self.note_writer_calls = 0
        self._scan_response = scan_response
        self.scan_calls = 0
        self.models: list[str] = []

    @property
    def total_calls(self) -> int:
        """Total LLM chat calls of every stage."""
        return (
            self.planner_calls
            + self.replan_calls
            + self.judge_calls
            + self.synthesiser_calls
            + self.fact_reader_calls
            + self.set_answer_calls
            + self.membership_calls
            + self.note_writer_calls
            + self.scan_calls
        )

    def route(self, *, model: str, messages: list[dict[str, Any]], **_: Any) -> Any:
        """Stand-in for ``OpenAIChatMixin._create_completion``."""
        self.models.append(model)
        system = next((m["content"] for m in messages if m["role"] == "system"), "")
        user = _text_of(
            next((m["content"] for m in messages if m["role"] == "user"), "")
        )
        if "search-query planning engine" in system:
            if "This is a RE-PLAN." in user:
                self.replan_calls += 1
                return make_chat_completion(
                    self._replan_response
                    if self._replan_response is not None
                    else self._planner_response
                )
            self.planner_calls += 1
            return make_chat_completion(self._planner_response)

        if "document-relevance judge" in system:
            self.judge_calls += 1
            if self._judge_response is None:
                raise AssertionError(
                    "judge call made but no judge_response was scripted"
                )
            return make_chat_completion(self._judge_response)

        if "You are a document fact reader" in system:
            self.fact_reader_calls += 1
            reply = self._fact_reader_response
            if reply is None:
                raise AssertionError(
                    "fact reader call made but no fact_reader_response was scripted"
                )
            return make_chat_completion(
                reply if isinstance(reply, str) else reply(user)
            )

        if "You are a set membership judge" in system:
            self.membership_calls += 1
            judged = self._membership_response
            if judged is None:
                raise AssertionError(
                    "membership call made but no membership_response was scripted"
                )
            return make_chat_completion(
                judged if isinstance(judged, str) else judged(user)
            )

        if "You are a document note writer" in system:
            self.note_writer_calls += 1
            return make_chat_completion(
                _scripted(self._note_writer_response, "note writer", user)
            )

        if "You are a candidate scanner" in system:
            self.scan_calls += 1
            return make_chat_completion(
                _scripted(self._scan_response, "candidate scanner", user)
            )

        if "You are a set-answer writer" in system:
            self.set_answer_calls += 1
            if self._set_answer_response is None:
                raise AssertionError(
                    "set-answer call made but no set_answer_response was scripted"
                )
            return make_chat_completion(self._set_answer_response)

        # Anything else is a synthesiser call.
        self.synthesiser_calls += 1
        index = min(self.synthesiser_calls - 1, len(self._synthesiser_responses) - 1)
        return make_chat_completion(self._synthesiser_responses[index])
