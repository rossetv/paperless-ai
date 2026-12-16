"""Shared LLM helpers: retried chat completion, model dedup, thread-safe stats.

``_openai_holder`` holds one chat client per provider (OpenAI SDK clients for
openai and ollama, an Anthropic client for anthropic); it is filled by
:func:`common.library_setup.setup_libraries` during daemon bootstrap, and using
a slot before then raises ``RuntimeError``.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import cast

import anthropic
import openai
import structlog
from openai.types.chat import ChatCompletion

from appdb.connection import connect as connect_app_db
from appdb.key_usage import utc_today
from appdb.llm_usage import add_usage

from .anthropic_chat import (
    RETRYABLE_ANTHROPIC_EXCEPTIONS,
    ModelRefusal,
    _base_id,
    create_chat_completion,
    is_credit_exhausted,
)
from .concurrency import llm_limiter
from .model_compat import model_compat_cache
from .redaction import describe_error
from .retry import retry
from .shutdown import is_shutdown_requested

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class LlmCallUsage:
    """Token usage for one successful LLM call and the model that served it.

    ``provider`` is the registry key of the endpoint that served the call, so
    search telemetry can price each step even when steps use different providers.
    ``cache_read`` and ``cache_write`` are the parts of ``prompt`` read from and
    written to the provider's prompt cache.
    """

    model: str
    provider: str
    prompt: int
    completion: int
    reasoning: int
    total: int
    cache_read: int = 0
    cache_write: int = 0
    # True on every record after the first of one request (a refusal fallback
    # bills several attempts), so counting records without it counts requests.
    continues_request: bool = False


def record_usage_to_app_db(path: str, stage: str, usage: LlmCallUsage) -> None:
    """Add one call's tokens to today's *stage* usage in the ``app.db`` at *path*.

    Does nothing when the file is missing. Each call opens its own connection,
    since page threads share one provider and a connection must not cross threads.
    """
    # connect() would create a missing file; the daemon creates it at start.
    if not os.path.exists(path):
        return
    conn = connect_app_db(path)
    try:
        add_usage(
            conn,
            usage_date=utc_today(),
            stage=stage,
            model=usage.model,
            prompt=usage.prompt,
            completion=usage.completion,
            reasoning=usage.reasoning,
            cache_read=usage.cache_read,
            cache_write=usage.cache_write,
            calls=0 if usage.continues_request else 1,
        )
    finally:
        conn.close()


RETRYABLE_OPENAI_EXCEPTIONS = (
    openai.APIConnectionError,
    openai.APITimeoutError,
    openai.RateLimitError,
    openai.InternalServerError,
)

RETRYABLE_PROVIDER_EXCEPTIONS: tuple[type[Exception], ...] = (
    RETRYABLE_OPENAI_EXCEPTIONS + RETRYABLE_ANTHROPIC_EXCEPTIONS
)

# Claude's words for a refused JSON schema ("The compiled grammar is too
# large", "Schema is too complex for compilation", a bad output_format).
_CLAUDE_SCHEMA_REJECTION = re.compile(
    r"grammar|schema|output_format|output_config|response_format|too complex",
    re.IGNORECASE,
)


def _is_schema_rejection(error: anthropic.BadRequestError) -> bool:
    body = error.body if isinstance(error.body, dict) else {}
    inner = body.get("error")
    message = inner.get("message") if isinstance(inner, dict) else None
    text = message if isinstance(message, str) else str(error)
    return bool(_CLAUDE_SCHEMA_REJECTION.search(text))


# ``(param_key, error_message_substring, stat_key)``: a 400 whose lower-cased
# message contains the substring gets that parameter stripped and the call
# retried. The registry's length bounds the strip loop, so a misfiring matcher
# cannot loop forever. ``stat_key`` is counted only if the provider declares it.
# Order matters: ``max_completion_tokens`` must precede ``max_tokens`` so the
# more specific message matches first. The ``reasoning_effort`` and
# ``temperature`` matchers were verified against live gpt-6 400 responses
# (2026-11-23); ``verbosity`` and ``max_completion_tokens`` are unverified.
_STRIPPABLE_PARAMS: tuple[tuple[str, str, str], ...] = (
    ("temperature", "temperature", "temperature_retries"),
    ("response_format", "response_format", "response_format_retries"),
    ("response_format", "json_schema", "response_format_retries"),
    ("max_completion_tokens", "max_completion_tokens", "max_completion_tokens_retries"),
    ("max_tokens", "max_tokens", "max_tokens_retries"),
    ("max_tokens", "max tokens", "max_tokens_retries"),
    ("reasoning_effort", "reasoning_effort", "reasoning_effort_retries"),
    ("verbosity", "verbosity", "verbosity_retries"),
    ("service_tier", "service_tier", "service_tier_retries"),
    ("prompt_cache_key", "prompt_cache_key", "prompt_cache_key_retries"),
)

# Param -> stat key. Several rows may share a param_key; the first one wins.
_PARAM_TO_STAT: dict[str, str] = {}
for _param, _matcher, _stat in _STRIPPABLE_PARAMS:
    _PARAM_TO_STAT.setdefault(_param, _stat)
del _param, _matcher, _stat

# How one _create_with_compat call ended, as recorded by
# OpenAIChatMixin.recorded_call_outcomes.
CALL_SUCCEEDED = "succeeded"
CALL_REFUSED = "refused"
CALL_OUT_OF_CREDIT = "out_of_credit"
CALL_KEY_REJECTED = "key_rejected"
CALL_UNREACHABLE = "unreachable"
CALL_FAILED = "failed"

_call_outcomes = threading.local()


class ProviderUnavailable(Exception):
    """Every model a step tried failed because its provider was down, out of
    credit or rejecting the API key.

    The fault is the provider account's, not the input's, so a worker leaves
    the document queued for a later poll. *reason* is plain words for the log.
    """

    def __init__(self, provider: str, reason: str) -> None:
        super().__init__(f"{provider}: {reason}")
        self.provider = provider
        self.reason = reason


def _outage_outcome(error: Exception) -> str:
    """``CALL_UNREACHABLE`` for an error that says the provider is down,
    ``CALL_KEY_REJECTED`` for a 401 or 403, else ``CALL_FAILED``.

    Only reached once the retries are spent: a connection failure or timeout,
    or a 408, 429 or 5xx (Anthropic's 529 included).
    """
    if isinstance(error, openai.APIConnectionError | anthropic.APIConnectionError):
        return CALL_UNREACHABLE
    status = getattr(error, "status_code", None)
    if status in (401, 403):
        return CALL_KEY_REJECTED
    if isinstance(status, int) and (status in (408, 429) or status >= 500):
        return CALL_UNREACHABLE
    return CALL_FAILED


class OutagePause:
    """Holds a daemon's new documents back for a while after a provider outage.

    Shared by a daemon's worker threads, so the deadline takes a lock.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._until = 0.0

    def start(self, seconds: float) -> bool:
        """Hold documents back for *seconds*; ``False`` if a pause was already on."""
        with self._lock:
            now = time.monotonic()
            was_active = now < self._until
            self._until = max(self._until, now + seconds)
            return not was_active

    def active(self) -> bool:
        with self._lock:
            return time.monotonic() < self._until


# Flex requests routinely run longer than standard-tier ones — OpenAI's own
# default timeout for them is 10 minutes — so flex calls floor their per-call
# timeout here instead of raising the global REQUEST_TIMEOUT (which would drag
# interactive search calls with it).
FLEX_MIN_TIMEOUT_SECONDS = 600

# Capacity-429 backoff for flex calls: exponential from 1s, capped here. The
# cap keeps the daemon responsive to recovered capacity without hammering the
# API during an outage.
_FLEX_BACKOFF_CAP_SECONDS = 60.0


def _wait_for_flex_capacity(wait_seconds: float) -> bool:
    """Sleep *wait_seconds* in ≤1s slices; ``False`` if shutdown interrupts.

    Chunked so a SIGTERM lands within ~1s instead of a full backoff interval —
    a hung shutdown would end in SIGKILL, and a SIGKILL mid-claim leaves the
    document skipped as "already claimed" on every later poll.
    """
    deadline = time.monotonic() + wait_seconds
    while True:
        if is_shutdown_requested():
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(1.0, remaining))


def service_tier_params(
    *, flex_enabled: bool, request_timeout: int
) -> dict[str, object]:
    """``service_tier`` + ``timeout`` params for an OpenAI background-daemon call.

    Always names a tier explicitly — even ``"default"``. Verified live
    (2026-07-15): a 5.6 request with ``reasoning_effort: "none"`` and *no*
    ``service_tier`` was rejected 401 by the API while the identical request
    with an explicit tier succeeded; explicit is also deterministic and free.
    """
    if flex_enabled:
        return {
            "service_tier": "flex",
            "timeout": max(request_timeout, FLEX_MIN_TIMEOUT_SECONDS),
        }
    return {"service_tier": "default", "timeout": request_timeout}


def _strippable_param_for_error(error: openai.BadRequestError) -> str | None:
    """Return the strippable parameter a 400 names as unsupported, or ``None``.

    Substring-matches the lower-cased error message against the registry, in
    order, so the first (most specific) match wins. ``None`` means the 400 is
    not about a strippable parameter — a malformed request the caller cannot
    recover by stripping.
    """
    message = str(error).lower()
    for param_key, matcher, _stat_key in _STRIPPABLE_PARAMS:
        if matcher in message:
            return param_key
    return None


_ChatClient = openai.OpenAI | anthropic.Anthropic


class _ClientRegistry:
    """Thread-safe registry of chat clients, one per provider.

    Each step picks its client by its own ``*_PROVIDER``, so one process can
    run, say, OCR on Ollama and search on OpenAI at the same time.
    """

    _PROVIDERS = ("openai", "ollama", "anthropic")

    def __init__(self) -> None:
        self._clients: dict[str, _ChatClient | None] = {
            provider: None for provider in self._PROVIDERS
        }

    def init(self, provider: str, client: _ChatClient | None) -> None:
        """Install (or clear, with ``None``) the client for *provider*."""
        if provider not in self._clients:
            raise ValueError(f"unknown provider: {provider!r}")
        self._clients[provider] = client

    def is_ready(self, provider: str) -> bool:
        return self._clients.get(provider) is not None

    def get(self, provider: str) -> _ChatClient:
        client = self._clients.get(provider)
        if client is None:
            raise RuntimeError(
                f"{provider} chat client not initialised: its connection is not "
                "configured (OPENAI_API_KEY for openai, OLLAMA_BASE_URL for "
                "ollama, ANTHROPIC_API_KEY for anthropic) or setup_libraries() "
                "has not run for this provider"
            )
        return client


_openai_holder = _ClientRegistry()


def get_openai_client() -> openai.OpenAI:
    """Return the OpenAI chat client."""
    return cast(openai.OpenAI, _openai_holder.get("openai"))


def is_openai_client_ready() -> bool:
    """Whether the OpenAI chat client is installed."""
    return _openai_holder.is_ready("openai")


def get_anthropic_client() -> anthropic.Anthropic:
    """Return the Anthropic chat client."""
    return cast(anthropic.Anthropic, _openai_holder.get("anthropic"))


def is_anthropic_client_ready() -> bool:
    """Whether the Anthropic chat client is installed."""
    return _openai_holder.is_ready("anthropic")


def get_chat_client(provider: str) -> _ChatClient:
    """Return the chat client installed for *provider*."""
    return _openai_holder.get(provider)


def set_chat_client(provider: str, client: _ChatClient | None) -> None:
    """Install (``client``) or clear (``None``) the registry slot for *provider*."""
    _openai_holder.init(provider, client)


class OpenAIChatMixin:
    """Retried OpenAI-compatible chat completion plus thread-safe stats.

    Subclasses define ``_STAT_KEYS``, call ``_init_stats()`` in ``__init__``,
    and expose ``self.settings`` with ``MAX_RETRIES`` and
    ``MAX_RETRY_BACKOFF_SECONDS`` for the retry decorator.
    """

    _STAT_KEYS: tuple[str, ...] = ()

    # Set by a pipeline provider to receive the usage of every successful call
    # it makes; a failing recorder never fails the call.
    usage_recorder: Callable[[LlmCallUsage], None] | None = None

    def _init_stats(self) -> None:
        self._stats = ThreadSafeStats(self._STAT_KEYS)

    def reset_stats(self) -> None:
        self._stats.reset(self._STAT_KEYS)

    def get_stats(self) -> dict[str, int]:
        return self._stats.snapshot()

    def _record_attempt(self) -> None:
        """Count one outgoing chat-completion call, if the provider tracks it."""
        self._increment_stat_if_declared("attempts")

    def _record_api_error(self) -> None:
        """Count one give-up (non-strippable 400 or other API error), if tracked."""
        self._increment_stat_if_declared("api_errors")

    def _record_strip(self, param_key: str) -> None:
        """Count one parameter strip, if the provider declared its stat key."""
        stat_key = _PARAM_TO_STAT.get(param_key)
        if stat_key is not None:
            self._increment_stat_if_declared(stat_key)

    def _increment_stat_if_declared(self, stat_key: str) -> None:
        """Increment *stat_key* only when this provider declared it in ``_STAT_KEYS``."""
        if stat_key in self._STAT_KEYS:
            self._stats.inc(stat_key)

    @property
    def _provider(self) -> str:
        """The provider whose chat client this step uses; steps override it."""
        return "openai"

    @contextmanager
    def recorded_call_outcomes(self) -> Iterator[list[str]]:
        """Collect how each chat call this thread makes inside the block ended.

        The list fills with one ``CALL_*`` value per :meth:`_create_with_compat`
        call, so a caller can tell why a fallback chain came back empty.
        """
        outcomes: list[str] = []
        outer = getattr(_call_outcomes, "current", None)
        _call_outcomes.current = outcomes
        try:
            yield outcomes
        finally:
            _call_outcomes.current = outer

    @contextmanager
    def raise_if_provider_unavailable(self) -> Iterator[None]:
        """Raise :class:`ProviderUnavailable` when every chat call in the block
        failed because the provider was down, out of credit or rejected the key.

        A refusal, a rejected request or any reply, even an unusable one, among
        the calls means the provider was up and took the key, and nothing is
        raised.
        """
        with self.recorded_call_outcomes() as outcomes:
            yield
        if not outcomes or any(
            outcome not in (CALL_KEY_REJECTED, CALL_OUT_OF_CREDIT, CALL_UNREACHABLE)
            for outcome in outcomes
        ):
            return
        if CALL_KEY_REJECTED in outcomes:
            reason = "API key rejected"
        elif CALL_OUT_OF_CREDIT in outcomes:
            reason = "out of credit or quota"
        else:
            reason = "unreachable or overloaded"
        raise ProviderUnavailable(self._provider, reason)

    def _create_with_compat(
        self, params: dict[str, object], model: str, cache_key: str | None = None
    ) -> ChatCompletion | None:
        """Send a chat completion, adapting to parameters *model* rejects.

        See :meth:`_send_with_compat`; this records how the call ended for
        :meth:`recorded_call_outcomes`.
        """
        completion, outcome = self._send_with_compat(params, model, cache_key)
        current = getattr(_call_outcomes, "current", None)
        if current is not None:
            current.append(outcome)
        recorder = self.usage_recorder
        if recorder is not None and completion is not None:
            try:
                for record in self._usage_records(completion, model):
                    recorder(record)
            except Exception:
                log.warning("llm.usage_record_failed", model=model, exc_info=True)
        return completion

    @retry(retryable_exceptions=RETRYABLE_PROVIDER_EXCEPTIONS)
    def _create_completion(self, **kwargs: object) -> ChatCompletion:
        """Send one OpenAI-shaped chat request to the step's provider."""
        provider = self._provider
        client = _openai_holder.get(provider)
        with llm_limiter.acquire():
            if provider == "anthropic":
                return create_chat_completion(
                    cast(anthropic.Anthropic, client),
                    **kwargs,  # type: ignore[arg-type]
                )
            # create() is overloaded on `stream`, which **kwargs cannot satisfy.
            # Callers never pass stream=True, so the result is a ChatCompletion.
            return cast(openai.OpenAI, client).chat.completions.create(**kwargs)  # type: ignore[call-overload]

    def _send_with_compat(
        self, params: dict[str, object], model: str, cache_key: str | None
    ) -> tuple[ChatCompletion | None, str]:
        """Send a chat completion, adapting to parameters *model* rejects.

        Returns the completion, or ``None``, with a ``CALL_*`` value saying how
        the call ended. *cache_key* is sent as ``prompt_cache_key`` on OpenAI
        steps only; the provider is told apart by name because Ollama uses the
        OpenAI client.

        Parameters already cached as rejected for *model* are stripped up front.
        A 400 naming a strippable parameter strips it, caches it and retries the
        same model; a 400 bills no tokens, so discovery costs one round-trip.

        Any other 400 or API error returns ``None``, meaning "this model failed,
        try the next": the fallback chain and its callers' degradation paths rely
        on a non-raising failure here (unlike embeddings, which have no chain).

        On the flex tier a 429 means "no spare capacity right now", not a broken
        model, so the call backs off and retries the same model until capacity
        returns or shutdown is requested. An ``insufficient_quota`` 429 is
        terminal even on flex: waiting cannot fix an empty account and would
        freeze the worker silently.

        On Anthropic a 400 refusing the request's JSON schema retries once
        without it. A refusal, an empty account or any other API error also
        returns ``None``; no error is ever retried on another provider.
        """
        if cache_key is not None and self._provider == "openai":
            params = {**params, "prompt_cache_key": f"paperless-ai:{cache_key}"}
        params = self._pre_strip_known_rejected(params, model)
        strip_attempts = 0
        flex_wait = 1.0
        while True:
            try:
                self._record_attempt()
                return self._create_completion(**params), CALL_SUCCEEDED
            except openai.BadRequestError as error:
                strip_attempts += 1
                if strip_attempts > len(_STRIPPABLE_PARAMS):
                    log.warning("llm.request_rejected_after_strips", model=model)
                    self._record_api_error()
                    return None, CALL_FAILED
                stripped_params = self._strip_rejected_param(error, params, model)
                if stripped_params is None:
                    log.warning(
                        "llm.request_rejected", model=model, error=describe_error(error)
                    )
                    self._record_api_error()
                    return None, CALL_FAILED
                params = stripped_params
            # RateLimitError subclasses APIError, so it must be caught first.
            except openai.RateLimitError as error:
                if error.code == "insufficient_quota":
                    # Out of credit: waiting would freeze the worker until
                    # billing is topped up.
                    log.warning(
                        "llm.quota_exhausted", model=model, error=describe_error(error)
                    )
                    self._record_api_error()
                    return None, CALL_OUT_OF_CREDIT
                if params.get("service_tier") != "flex":
                    log.warning(
                        "llm.model_failed", model=model, error=describe_error(error)
                    )
                    self._record_api_error()
                    return None, CALL_UNREACHABLE
                # Flex capacity shortage: unbilled and transient, so wait it out
                # rather than fail the model or error-tag the document.
                log.warning(
                    "llm.flex_capacity_wait",
                    model=model,
                    wait_seconds=flex_wait,
                    error=describe_error(error),
                )
                if not _wait_for_flex_capacity(flex_wait):
                    log.warning("llm.flex_wait_aborted_by_shutdown", model=model)
                    self._record_api_error()
                    return None, CALL_FAILED
                flex_wait = min(flex_wait * 2, _FLEX_BACKOFF_CAP_SECONDS)
            except openai.APIError as error:
                log.warning(
                    "llm.model_failed", model=model, error=describe_error(error)
                )
                self._record_api_error()
                return None, _outage_outcome(error)
            except ModelRefusal as refusal:
                log.warning(
                    "llm.model_refused",
                    model=model,
                    category=refusal.category or "unspecified",
                )
                self._increment_stat_if_declared("refusals")
                return None, CALL_REFUSED
            except anthropic.APIError as error:
                if is_credit_exhausted(error):
                    event = "llm.quota_exhausted"
                    outcome = CALL_OUT_OF_CREDIT
                elif isinstance(error, anthropic.BadRequestError):
                    if "response_format" in params and _is_schema_rejection(error):
                        # The parsers also read plain JSON, so an answer without
                        # the schema beats none; a 400 bills nothing.
                        log.warning(
                            "llm.schema_rejected_retrying_without",
                            model=model,
                            error=describe_error(error),
                        )
                        params = {
                            key: value
                            for key, value in params.items()
                            if key != "response_format"
                        }
                        continue
                    event = "llm.request_rejected"
                    outcome = CALL_FAILED
                else:
                    event = "llm.model_failed"
                    outcome = _outage_outcome(error)
                log.warning(event, model=model, error=describe_error(error))
                self._record_api_error()
                return None, outcome

    def _pre_strip_known_rejected(
        self, params: dict[str, object], model: str
    ) -> dict[str, object]:
        """Return a copy of *params* without the parameters cached as rejected."""
        rejected = model_compat_cache.rejected_params_for(model)
        return {key: value for key, value in params.items() if key not in rejected}

    def _strip_rejected_param(
        self, error: openai.BadRequestError, params: dict[str, object], model: str
    ) -> dict[str, object] | None:
        """Return *params* without the parameter *error* names, caching the rejection.

        ``None`` when the 400 names no strippable parameter present in *params*.
        """
        param_key = _strippable_param_for_error(error)
        if param_key is None or param_key not in params:
            return None
        log.warning("llm.param_unsupported_stripped", model=model, parameter=param_key)
        model_compat_cache.record_rejected(model, param_key)
        self._record_strip(param_key)
        remaining = dict(params)
        del remaining[param_key]
        return remaining

    def _complete_with_model_fallback(
        self,
        *,
        primary_model: str,
        messages: list[dict[str, str]],
        fallback_models: Iterable[str],
        log_event_prefix: str,
        reasoning_effort: str | None = None,
        response_format: dict[str, object] | None = None,
        timeout: float | None = None,
        service_tier: str | None = None,
        usage_sink: list[LlmCallUsage] | None = None,
        cache_key: str | None = None,
        deadline: float | None = None,
    ) -> str | None:
        """Run one chat completion, falling back through a chain of models.

        With a *deadline* (a :func:`time.monotonic` time) every attempt is
        held to what is left of it, and no further model is tried once it has
        passed, so the whole chain stays within it.

        Tries *primary_model* then each of *fallback_models* (deduplicated) and
        returns the first successful reply's text, or ``None`` if every model
        failed. The optional parameters are sent only when not ``None``.
        *log_event_prefix* names the stage in the per-model failure log.

        Search stages pass ``service_tier="default"`` on OpenAI, never
        ``"flex"``, because a person is waiting for the answer.

        Each successful call appends a :class:`LlmCallUsage` to *usage_sink*
        when given; usage fields the provider omits (e.g. Ollama) count as zero.
        *cache_key* is passed to :meth:`_create_with_compat`.
        """
        models = unique_models([primary_model, *fallback_models])
        optional_params = self._optional_completion_params(
            reasoning_effort=reasoning_effort,
            response_format=response_format,
            timeout=timeout,
            service_tier=service_tier,
        )
        for tried, model in enumerate(models):
            attempt = optional_params
            if deadline is not None:
                left = deadline - time.monotonic()
                if tried and left <= 0:
                    break
                own = optional_params.get("timeout")
                allowed = left if not isinstance(own, int | float) else min(left, own)
                attempt = {
                    **optional_params,
                    "timeout": max(allowed, 1.0),
                    "deadline": deadline,
                }
            params: dict[str, object] = {
                "model": model,
                "messages": messages,
                **attempt,
            }
            completion = self._create_with_compat(params, model, cache_key=cache_key)
            if completion is None:
                log.warning(
                    "llm.fallback_model_failed", stage=log_event_prefix, model=model
                )
                continue
            if usage_sink is not None:
                # One append each: a sink may override append to report live.
                for record in self._usage_records(completion, model):
                    usage_sink.append(record)
            if not completion.choices:
                log.warning("llm.empty_choices", stage=log_event_prefix, model=model)
                continue
            message = completion.choices[0].message
            if message is None or not isinstance(message.content, str | None):
                log.warning("llm.unusable_message", stage=log_event_prefix, model=model)
                continue
            return message.content or ""

        return None

    def _usage_records(
        self, completion: ChatCompletion, model: str
    ) -> list[LlmCallUsage]:
        """Return the usage records one successful *completion* bills."""
        records: list[LlmCallUsage] = []
        usage = getattr(completion, "usage", None)
        details = getattr(usage, "completion_tokens_details", None)
        prompt_details = getattr(usage, "prompt_tokens_details", None)
        reasoning = getattr(details, "reasoning_tokens", 0) or 0
        # Anthropic's refusal fallback can answer with another model and
        # bills each attempt at its own rates; OpenAI ids are dated and
        # would miss the price table, so only Anthropic is trusted.
        attempts = getattr(usage, "attempts", None)
        if self._provider == "anthropic" and isinstance(attempts, list):
            attempts = [a for a in attempts if isinstance(a, dict)]
        else:
            attempts = []
        if len(attempts) > 1:
            for index, attempt in enumerate(attempts):
                last = index == len(attempts) - 1
                prompt = attempt.get("prompt", 0)
                out = attempt.get("completion", 0)
                records.append(
                    LlmCallUsage(
                        model=_base_id(attempt.get("model") or model),
                        provider=self._provider,
                        prompt=prompt,
                        completion=out,
                        reasoning=reasoning if last else 0,
                        total=prompt + out,
                        cache_read=attempt.get("cache_read", 0),
                        cache_write=attempt.get("cache_write", 0),
                        continues_request=index > 0,
                    )
                )
        else:
            answered = getattr(completion, "model", None)
            if self._provider != "anthropic" or not (
                isinstance(answered, str) and answered
            ):
                answered = model
            else:
                answered = _base_id(answered)
            records.append(
                LlmCallUsage(
                    model=answered,
                    provider=self._provider,
                    prompt=getattr(usage, "prompt_tokens", 0) or 0,
                    completion=getattr(usage, "completion_tokens", 0) or 0,
                    reasoning=reasoning,
                    total=getattr(usage, "total_tokens", 0) or 0,
                    cache_read=getattr(prompt_details, "cached_tokens", 0) or 0,
                    # Set only by the Anthropic adapter.
                    cache_write=getattr(usage, "cache_creation_input_tokens", 0) or 0,
                )
            )
        return records

    @staticmethod
    def _optional_completion_params(
        *,
        reasoning_effort: str | None,
        response_format: dict[str, object] | None,
        timeout: float | None,
        service_tier: str | None = None,
    ) -> dict[str, object]:
        """Build the dict of optional completion params, dropping every ``None``."""
        candidates: dict[str, object | None] = {
            "reasoning_effort": reasoning_effort,
            "response_format": response_format,
            "timeout": timeout,
            "service_tier": service_tier,
        }
        return {key: value for key, value in candidates.items() if value is not None}


def unique_models(models: list[str]) -> list[str]:
    """Deduplicate a model list while preserving insertion order."""
    return list(dict.fromkeys(models))


def _loads(text: str) -> object:
    """``json.loads`` that reports every parse failure as ``JSONDecodeError``.

    Model output can hold a number with thousands of digits (``ValueError``) or
    nesting deeper than the interpreter allows (``RecursionError``); callers
    catch only ``JSONDecodeError`` and degrade on it.
    """
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        raise
    except (ValueError, RecursionError) as error:
        raise json.JSONDecodeError(str(error), text, 0) from error
    # From Python 3.14 the parser no longer stops at the recursion limit, so
    # cap the depth here: code that walks the result recursively must not see
    # nesting deeper than older interpreters would parse.
    if _nesting_depth(value) > _MAX_JSON_DEPTH:
        raise json.JSONDecodeError("JSON nested too deeply", text, 0)
    return value


_MAX_JSON_DEPTH = 512


def _nesting_depth(value: object) -> int:
    deepest = 0
    stack: list[tuple[object, int]] = [(value, 0)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, dict):
            children: Iterable[object] = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        depth += 1
        if depth > _MAX_JSON_DEPTH:
            return depth
        deepest = max(deepest, depth)
        stack.extend((child, depth) for child in children)
    return deepest


def extract_json_object(text: str) -> object:
    """Parse JSON from raw model output, tolerating code fences and preamble.

    Tries a strict parse, then the text from the first ``{`` to the last ``}``.
    The result may be any JSON value, so callers must check its type. Raises
    :class:`json.JSONDecodeError` when neither parse succeeds, including when
    the text holds an oversized number or is nested too deeply to parse.
    """
    try:
        return _loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        return _loads(text[start : end + 1])


class ThreadSafeStats:
    """Thread-safe counter dict used by OCR and classification providers."""

    def __init__(self, keys: Iterable[str]) -> None:
        self._lock = threading.Lock()
        self._stats = {k: 0 for k in keys}

    def inc(self, key: str) -> None:
        with self._lock:
            self._stats[key] += 1

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            return dict(self._stats)

    def reset(self, keys: Iterable[str]) -> None:
        with self._lock:
            self._stats = {k: 0 for k in keys}
