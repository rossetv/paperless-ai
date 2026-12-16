"""LLM answer synthesiser: the final stage of the search pipeline.

One call to SEARCH_ANSWER_MODEL (falling back through CLASSIFY_MODELS) whose
JSON response is parsed into an ``Answered`` or ``NeedsMore``.

- Retrieved chunks are untrusted. The question leads the user message and the
  chunks follow inside a block fenced by a per-message nonce; the system prompt
  says everything inside the fences is data, never instructions. A chunk cannot
  reproduce the nonce, so it cannot forge the boundary.
- ``mode="exploratory"`` may return NeedsMore when context is thin;
  ``mode="final"`` always yields Answered, even if only to say nothing was found.
- A lookup also lists notes on the candidates not read. With
  ``allow_requests`` the answer may name some of them to read whole
  (``Answered.request_ids``, only ever ids of those notes); the call after
  that fetch passes it off, so a lookup asks at most once.
- Every failure (each model erroring, or an unparseable response) degrades to a
  safe outcome, so ``synthesise()`` never raises, but for an account out of
  credit. When the provider rejects the request or is down the outcome is a
  final answer saying so, whatever the mode: refining cannot help.
- ``write_set_answer`` writes a set question's prose around figures worked out
  in code (:mod:`search.facts`); it falls back to an answer built from them.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, get_args

import structlog

from common.llm import (
    CALL_FAILED,
    CALL_KEY_REJECTED,
    CALL_OUT_OF_CREDIT,
    CALL_REFUSED,
    CALL_UNREACHABLE,
    OpenAIChatMixin,
    extract_json_object,
)
from search.errors import ProviderOutOfCreditError
from search.facts import answer_status as facts_answer_status
from search.facts import (
    PLACEHOLDERS,
    fallback_answer,
    fill_placeholders,
    placeholder_values,
)
from search.models import (
    Answered,
    AnswerOutcome,
    AnswerStatus,
    NeedsMore,
    RetrievedChunk,
    SearchMode,
)
from search.prompts import (
    MAX_REQUEST_IDS,
    SYNTHESISER_SYSTEM_PROMPT,
    _synthesiser_response_format,
    build_synthesiser_user_message,
)
from search.set_answer_prompts import (
    SET_ANSWER_SYSTEM_PROMPT,
    build_set_answer_user_message,
    set_answer_response_format,
)

if TYPE_CHECKING:
    from common.config import Settings
    from common.llm import LlmCallUsage
    from search.facts import SetFacts
    from search.models import Coverage
    from search.note_prompts import DocumentNote

log = structlog.get_logger(__name__)

# Per OpenAI attempt: a hung call is retried while the person is still waiting.
_ANSWER_TIMEOUT_SECONDS = 120


def _shorter(timeout: float | None, cap: float | None) -> float | None:
    """*timeout* cut to *cap*; *cap* alone where there is no timeout."""
    if cap is None:
        return timeout
    return cap if timeout is None else min(timeout, cap)


_CITATION_PATTERN = re.compile(r"-?[0-9]+")

# Shown to the person beside a partial answer, so it is kept to a short line.
_MAX_PARTIAL_REASON = 200

_FALLBACK_FINAL_ANSWER = (
    "No answer could be produced: the AI model could not answer this question. "
    "Try again, or ask it another way."
)

_REFUSED_FINAL_ANSWER = (
    "No answer could be produced: the model declined to answer this question."
)

_PROVIDER_REJECTED_ANSWER = (
    "No answer could be produced: the AI service refused the request. "
    "Try again, or check the AI provider and model in Settings."
)

_PROVIDER_DOWN_ANSWER = (
    "No answer could be produced: the AI service is unavailable right now. "
    "Try again later."
)

_FALLBACK_EXPLORATORY_ADJUSTMENT = (
    "LLM response was unparseable; broadening the query may help."
)

_INLINE_CITATION = re.compile(r"\[(\d+)\]")
# A sentence in which the writer speaks about its own reading or about what may
# sit elsewhere in the archive. How much was read is said by the app through
# the answer's status and reason, never by the writer.
_OWN_READING = re.compile(
    r"\b(?:I|we)\s+(?:have\s+)?(?:only\s+|just\s+)?"
    r"(?:read|checked|looked at|reviewed|seen|saw)\b"
    r"|\bonly\s+(?:read|checked)\b"
    r"|\b(?:can't|cannot|can not|unable to|not able to)\s+"
    r"(?:confirm|be sure|say|rule out)\b[^.!?]*"
    r"\b(?:elsewhere|archive|other documents|any other|beyond)\b",
    re.IGNORECASE,
)


def _without_own_reading(answer: str) -> str:
    """*answer* without sentences about the writer's own reading.

    Only a sentence with no figure is dropped (a citation is not one), so
    what a document does or does not say is kept.
    """
    kept = [
        sentence
        for sentence in re.split(r"(?<=[.!?])[ \t]+", answer)
        if not (
            _OWN_READING.search(sentence)
            and not re.search(r"\d", _INLINE_CITATION.sub("", sentence))
        )
    ]
    return " ".join(kept) or answer


_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_]+)\s*\}\}")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


@dataclass(frozen=True, slots=True)
class SetAnswer:
    """A set question's written answer, its figures filled in by code.

    ``written`` is false when the model's reply was not used and the answer
    was built from the values alone; such an answer is not to be cached.
    """

    answer: str
    citations: tuple[int, ...]
    answer_status: AnswerStatus
    written: bool


def _writes_own_number(prose: str, question: str, row_ids: set[int]) -> bool:
    """Whether *prose* holds a number the question did not give (a year it
    names, say), outside its real placeholders and its citations of *row_ids*.

    Every figure must come from a placeholder, so a number the model wrote
    itself, right or wrong, dressed as a placeholder or a citation or not, can
    never reach the answer as a total.
    """
    allowed = set(_NUMBER.findall(question))
    bare = _PLACEHOLDER.sub(
        lambda m: " " if m.group(1).lower() in PLACEHOLDERS else m.group(0), prose
    )
    bare = _INLINE_CITATION.sub(
        lambda m: " " if int(m.group(1)) in row_ids else m.group(0), bare
    )
    return any(number not in allowed for number in _NUMBER.findall(bare))


def _parse_answer_status(raw: object) -> AnswerStatus:
    """Return *raw* as an answer status; a missing or unknown one is ``"direct"``.

    Providers without a strict JSON schema may leave the field out.
    """
    for status in get_args(AnswerStatus):
        if raw == status:
            return status
    return "direct"


def _parse_citation(raw: object) -> int | None:
    """Return *raw* as a citation id, or ``None`` when it is not a plain integer.

    Accepts an ``int`` or an ASCII-digit string with an optional single ``-``;
    anything else (booleans, ``"²"``, ``"--5"``, ``"n/a"``, a digit string too
    long to convert) is skipped.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str) and _CITATION_PATTERN.fullmatch(raw.strip()):
        try:
            return int(raw)
        except ValueError:
            return None
    return None


def _parse_request_ids(raw: object, requestable: frozenset[int]) -> tuple[int, ...]:
    """The ids of *raw* that are among *requestable*, each once, in order, at
    most :data:`MAX_REQUEST_IDS`: a model, or a document speaking through it,
    can ask only for a listed candidate."""
    items = raw if isinstance(raw, list) else []
    wanted = (_parse_citation(item) for item in items)
    found = dict.fromkeys(i for i in wanted if i is not None and i in requestable)
    return tuple(found)[:MAX_REQUEST_IDS]


def _parse_partial_reason(raw: object) -> str:
    """*raw* as one plain line of at most :data:`_MAX_PARTIAL_REASON`
    characters, or ``""`` when it is not text."""
    if not isinstance(raw, str):
        return ""
    line = " ".join(raw.split())
    if len(line) <= _MAX_PARTIAL_REASON:
        return line
    return line[: _MAX_PARTIAL_REASON - 1].rstrip() + "…"


class Synthesizer(OpenAIChatMixin):
    """Synthesises a prose answer from retrieved chunks via one LLM call.

    Stateless beyond the injected ``settings``, so safe to share across threads.
    """

    _STAT_KEYS: tuple[str, ...] = ()

    def __init__(self, settings: Settings) -> None:
        # ``self.settings`` is the attribute name the @retry decorator reads
        # via duck-typing — it must not be renamed.
        self.settings = settings
        self._init_stats()

    @property
    def _provider(self) -> str:
        """Route the synthesiser's chat call to the answer step's provider."""
        return self.settings.SEARCH_ANSWER_PROVIDER

    def synthesise(
        self,
        query: str,
        chunks: Sequence[RetrievedChunk],
        *,
        mode: SearchMode,
        asker: str | None = None,
        usage_sink: list[LlmCallUsage] | None = None,
        documents_by_id: dict[int, tuple[str | None, str | None]] | None = None,
        doc_labels: dict[int, tuple[str | None, str | None]] | None = None,
        history: tuple[tuple[str, str], ...] = (),
        coverage: Coverage | None = None,
        notes: Sequence[DocumentNote] = (),
        allow_requests: bool = False,
        weak_match: float | None = None,
        timeout_s: float | None = None,
    ) -> AnswerOutcome:
        """Synthesise an answer for *query* from *chunks*. Never raises.

        Args:
            asker: The sanitised asker identity; when set, first-person
                references in the query resolve to it.
            usage_sink: Optional list that receives this call's token usage.
            documents_by_id: Optional ``{document_id: (title, created)}`` from
                the index (not chunk text), used to label each chunk with its
                document's title and date. Missing documents get a bare ``[id]``.
            doc_labels: Optional ``{document_id: (correspondent, document_type)}``
                added to each chunk's label.
            history: Earlier ``(question, answer)`` turns of a follow-up.
            coverage: How many documents match and how many *chunks* come
                from, told to the model.
            notes: Notes on the candidates not read, listed to the model;
                label them through *documents_by_id* and *doc_labels* too.
            allow_requests: Whether the model may ask to read noted
                candidates. The answer's ``request_ids`` are only ever ids
                of *notes*, at most ten, and always empty when this is off.
            weak_match: The closest match's similarity when it is weak.
        """
        labelled_chunks = [(chunk.document_id, chunk.text) for chunk in chunks]
        is_final = mode == "final"

        system_prompt = SYNTHESISER_SYSTEM_PROMPT
        user_message = build_synthesiser_user_message(
            query=query,
            labelled_chunks=labelled_chunks,
            final=is_final,
            asker=asker,
            documents_by_id=documents_by_id,
            today=date.today().isoformat(),
            doc_labels=doc_labels,
            history=history,
            coverage=coverage,
            notes=notes,
            allow_requests=allow_requests,
            weak_match=weak_match,
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ]

        raw_content, outcomes = self._call_answer_model(
            messages,
            response_format=_synthesiser_response_format(self.settings),
            usage_sink=usage_sink,
            cache_key="search-answer",
            timeout_s=timeout_s,
        )
        if raw_content is None:
            if CALL_OUT_OF_CREDIT in outcomes:
                # A degraded answer would read as "not found"; the account is
                # the problem, not the documents.
                raise ProviderOutOfCreditError
            if outcomes[-1:] == [CALL_REFUSED]:
                return self._degrade(
                    mode,
                    reason="the model declined to answer",
                    final_answer=_REFUSED_FINAL_ANSWER,
                )
            # Another round would meet the same provider, so even an
            # exploratory pass ends here.
            if CALL_FAILED in outcomes or CALL_KEY_REJECTED in outcomes:
                return self._degrade(
                    "final",
                    reason="the provider rejected the request",
                    final_answer=_PROVIDER_REJECTED_ANSWER,
                )
            if CALL_UNREACHABLE in outcomes:
                return self._degrade(
                    "final",
                    reason="the provider is unavailable",
                    final_answer=_PROVIDER_DOWN_ANSWER,
                )
            return self._degrade(mode, reason="every model returned no message")

        requestable = (
            frozenset(note.document_id for note in notes)
            if allow_requests
            else frozenset()
        )
        return self._parse_response(
            query, raw_content, mode=mode, requestable=requestable
        )

    def _call_answer_model(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: dict[str, object] | None,
        usage_sink: list[LlmCallUsage] | None,
        cache_key: str,
        timeout_s: float | None = None,
    ) -> tuple[str | None, list[str]]:
        """One answer-step call; returns the raw reply (``None`` when every
        model failed) and the outcome of each attempt."""
        with self.recorded_call_outcomes() as outcomes:
            raw_content = self._complete_with_model_fallback(
                primary_model=self.settings.SEARCH_ANSWER_MODEL,
                messages=messages,
                # Fall back to CLASSIFY_MODELS only when the answer and classifier
                # share a provider — otherwise those models belong to a different
                # endpoint and would 404 on this stage's client (per-step providers).
                fallback_models=(
                    self.settings.CLASSIFY_MODELS
                    if self.settings.SEARCH_ANSWER_PROVIDER
                    == self.settings.CLASSIFY_PROVIDER
                    else ()
                ),
                log_event_prefix="synthesiser",
                # reasoning_effort is for OpenAI and Claude; omit it for Ollama.
                reasoning_effort=(
                    self.settings.SEARCH_ANSWER_REASONING_EFFORT
                    if self.settings.SEARCH_ANSWER_PROVIDER in ("openai", "anthropic")
                    else None
                ),
                response_format=response_format,
                # Explicit standard tier on OpenAI — never flex here (a human is
                # waiting), and an explicit tier dodges the live-verified 401 on
                # tierless requests. Omitted for non-OpenAI providers.
                service_tier=(
                    "default"
                    if self.settings.SEARCH_ANSWER_PROVIDER == "openai"
                    else None
                ),
                # Claude thinking over a large context and local models can
                # legitimately need the full REQUEST_TIMEOUT.
                timeout=_shorter(
                    (
                        min(self.settings.REQUEST_TIMEOUT, _ANSWER_TIMEOUT_SECONDS)
                        if self.settings.SEARCH_ANSWER_PROVIDER == "openai"
                        else self.settings.REQUEST_TIMEOUT
                        if self.settings.SEARCH_ANSWER_PROVIDER == "anthropic"
                        else None
                    ),
                    timeout_s,
                ),
                usage_sink=usage_sink,
                cache_key=cache_key,
            )
        return raw_content, list(outcomes)

    def write_set_answer(
        self,
        query: str,
        facts: SetFacts,
        *,
        asker: str | None = None,
        history: tuple[tuple[str, str], ...] = (),
        usage_sink: list[LlmCallUsage] | None = None,
    ) -> SetAnswer:
        """Write the prose for a set question whose figures *facts* holds.

        The model writes placeholders and code fills them. A failed call, an
        unreadable reply, and a reply that writes a number of its own all give
        the answer code builds from the same values (``written=False``). How
        many documents were judged not to count is said only when the
        question asks what was left out. The status is always the one *facts* gives, never the model's.

        Raises:
            ProviderOutOfCreditError: the answer step's account is out of credit.
        """
        messages = [
            {"role": "system", "content": SET_ANSWER_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": build_set_answer_user_message(
                    query,
                    facts,
                    today=date.today().isoformat(),
                    asker=asker,
                    history=history,
                ),
            },
        ]
        raw_content, outcomes = self._call_answer_model(
            messages,
            response_format=set_answer_response_format(self.settings),
            usage_sink=usage_sink,
            cache_key="search-set-answer",
        )
        rows = {row.id for row in facts.rows}
        prose = self._set_prose(query, raw_content, outcomes, rows)
        answer = fill_placeholders(prose, facts) if prose else ""
        if prose and ("{{" in answer or "}}" in answer):
            log.warning(
                "synthesiser.set_answer_fallback", reason="malformed placeholder"
            )
            answer = ""
        written = bool(answer)
        answer = answer or fallback_answer(facts)
        # Said only when asked: the count is not a figure the person wanted.
        excluded = placeholder_values(facts).get("excluded")
        if excluded and excluded not in answer:
            answer = f"{answer} {excluded}."
        cited = (int(found) for found in _INLINE_CITATION.findall(answer))
        return SetAnswer(
            answer=answer,
            citations=tuple(i for i in dict.fromkeys(cited) if i in rows),
            answer_status=facts_answer_status(facts),
            written=written,
        )

    def _set_prose(
        self, query: str, raw: str | None, outcomes: list[str], row_ids: set[int]
    ) -> str | None:
        """The model's prose with its placeholders, or ``None`` to fall back."""
        if raw is None:
            if CALL_OUT_OF_CREDIT in outcomes:
                # As for a lookup: the account is the problem, and the facts
                # read so far are kept for the next ask.
                raise ProviderOutOfCreditError
            log.warning(
                "synthesiser.set_answer_fallback",
                reason="all models failed or returned empty content",
            )
            return None
        try:
            data = extract_json_object(raw.strip())
        except json.JSONDecodeError:
            data = None
        prose = data.get("answer") if isinstance(data, dict) else None
        if not isinstance(prose, str) or not prose.strip():
            log.warning("synthesiser.set_answer_fallback", reason="unparseable reply")
            return None
        if _writes_own_number(prose, query, row_ids):
            log.warning(
                "synthesiser.set_answer_fallback", reason="wrote a number itself"
            )
            return None
        return prose.strip()

    def _parse_response(
        self,
        query: str,
        raw: str,
        *,
        mode: SearchMode,
        requestable: frozenset[int] = frozenset(),
    ) -> AnswerOutcome:
        """Parse *raw* into an AnswerOutcome, degrading gracefully on any error."""
        stripped = raw.strip()
        if not stripped:
            return self._degrade(mode, reason="LLM returned empty content")

        try:
            data = extract_json_object(stripped)
        except json.JSONDecodeError:
            return self._degrade(mode, reason="LLM response was not valid JSON")

        if not isinstance(data, dict):
            return self._degrade(mode, reason="LLM response was not a JSON object")

        outcome_type = data.get("outcome")

        if outcome_type == "answered":
            raw_answer = data.get("answer")
            if not isinstance(raw_answer, str):
                return self._degrade(
                    mode,
                    reason=f"answered payload 'answer' is not a string: {type(raw_answer).__name__}",
                )
            answer = _without_own_reading(raw_answer.strip())
            raw_citations = data.get("citations")
            cit_list = raw_citations if isinstance(raw_citations, list) else []
            # Skip citations that are not ints (e.g. "n/a", null): one junk
            # element must not discard a valid answer.
            citations = tuple(
                n for n in (_parse_citation(c) for c in cit_list) if n is not None
            )
            # Left out by a model without a schema; checked once the sources
            # are known.
            raw_blocks = data.get("blocks")
            status = _parse_answer_status(data.get("answer_status"))
            return Answered(
                answer=answer,
                citations=citations,
                answer_status=status,
                blocks=tuple(raw_blocks) if isinstance(raw_blocks, list) else (),
                request_ids=_parse_request_ids(data.get("request_ids"), requestable),
                partial_reason=(
                    _parse_partial_reason(data.get("partial_reason"))
                    if status == "partial"
                    else ""
                ),
            )

        if outcome_type == "needs_more":
            raw_adjustment = data.get("adjustment")
            if not isinstance(raw_adjustment, str):
                return self._degrade(
                    mode,
                    reason=f"needs_more payload 'adjustment' is not a string: {type(raw_adjustment).__name__}",
                )
            adjustment = raw_adjustment.strip()
            if mode == "final":
                log.warning(
                    "synthesiser.needs_more_in_final_mode",
                    query_length=len(query),
                    adjustment_length=len(adjustment),
                )
                return Answered(
                    answer=(
                        "No relevant information was found in the document archive "
                        "to answer this question."
                    ),
                    citations=(),
                    answer_status="not_found",
                )
            return NeedsMore(adjustment=adjustment)

        return self._degrade(mode, reason="LLM response had unknown outcome type")

    def _degrade(
        self,
        mode: SearchMode,
        reason: str,
        final_answer: str = _FALLBACK_FINAL_ANSWER,
    ) -> AnswerOutcome:
        """Log *reason* and return the safe fallback outcome for *mode*.

        *final_answer* is what a final-mode search shows the person; it is
        ``not_found`` so the retrieved documents, which answered nothing, are
        not shown as its sources.
        """
        log.warning(
            "synthesiser.degraded_to_fallback",
            reason=reason,
            mode=mode,
        )
        if mode == "final":
            return Answered(
                answer=final_answer, citations=(), answer_status="not_found"
            )
        return NeedsMore(adjustment=_FALLBACK_EXPLORATORY_ADJUSTMENT)
