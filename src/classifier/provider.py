"""Classification provider with model fallback.

It always requests temperature and (on OpenAI and Anthropic) a ``json_schema``
response format; :class:`~common.llm.OpenAIChatMixin` strips whatever a model
rejects.
"""

from __future__ import annotations

import json
import os

import structlog

from openai.types.chat import ChatCompletion

from appdb.connection import connect as connect_app_db
from appdb.key_usage import utc_today
from appdb.llm_usage import add_usage
from common.anthropic_chat import _base_id
from common.config import Settings
from common.llm import (
    LlmCallUsage,
    OpenAIChatMixin,
    service_tier_params,
    unique_models,
)
from common.prompt_fences import build_data_fence
from .prompts import (
    CLASSIFICATION_JSON_SCHEMA,
    CLASSIFICATION_PROMPT,
    DEFAULT_CLASSIFY_TEMPERATURE,
    DOCUMENT_FENCE_LABEL,
    TAXONOMY_DATA_NOTE,
)
from .result import ClassificationResult, parse_classification_response
from .taxonomy import TaxonomyContext

log = structlog.get_logger(__name__)


class ClassificationProvider(OpenAIChatMixin):
    """Classifies document text using OpenAI, Anthropic or Ollama chat completions."""

    # reasoning_effort strips are deliberately not counted.
    _STAT_KEYS = (
        "attempts",
        "api_errors",
        "invalid_json",
        "fallback_successes",
        "temperature_retries",
        "response_format_retries",
        "max_tokens_retries",
    )

    def __init__(self, settings: Settings):
        self.settings = settings
        self._init_stats()
        self.usage_recorder = self._record_usage

    def _record_usage(self, usage: LlmCallUsage) -> None:
        """Add one call's tokens to today's classifier usage in ``app.db``."""
        path = self.settings.APP_DB_PATH
        # connect() would create a missing file; the daemon creates it at start.
        if not os.path.exists(path):
            return
        conn = connect_app_db(path)
        try:
            add_usage(
                conn,
                usage_date=utc_today(),
                stage="classifier",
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

    @property
    def _provider(self) -> str:
        """Route classification's chat calls to the classify step's provider."""
        return self.settings.CLASSIFY_PROVIDER

    def classify_text(
        self,
        text: str,
        taxonomy: TaxonomyContext,
        truncation_note: str | None = None,
    ) -> tuple[ClassificationResult | None, str]:
        """Classify OCR text, returning ``(result, model_used)``.

        Tries each of ``CLASSIFY_MODELS`` in order; ``(None, "")`` if all fail.
        """
        if not text.strip():
            log.warning("classification.empty_content")
            return None, ""

        user_content = self._user_content(text, taxonomy, truncation_note)
        messages: list[dict[str, object]] = [
            {"role": "system", "content": CLASSIFICATION_PROMPT},
            {"role": "user", "content": user_content},
        ]

        models_to_try = unique_models(self.settings.CLASSIFY_MODELS)
        primary_model = models_to_try[0] if models_to_try else ""

        for model in models_to_try:
            params = self._build_params(model, messages)
            response = self._create_with_compat(params, model, cache_key="classify")
            if response is None:
                continue

            if not response.choices:
                log.warning("classification.empty_choices", model=model)
                continue

            message = response.choices[0].message
            if message is None or not isinstance(message.content, str | None):
                log.warning("classification.unusable_message", model=model)
                continue

            try:
                content = message.content or ""
                result = parse_classification_response(content)
                if model != primary_model:
                    self._stats.inc("fallback_successes")
                return result, self._answering_model(response, model)
            except (json.JSONDecodeError, ValueError) as error:
                log.warning(
                    "classification.response_invalid",
                    model=model,
                    error=type(error).__name__,
                )
                self._stats.inc("invalid_json")
                continue

        log.error("classification.all_models_failed")
        return None, ""

    def _user_content(
        self,
        text: str,
        taxonomy: TaxonomyContext,
        truncation_note: str | None,
    ) -> str | list[dict[str, object]]:
        """The user message: one string, or on Anthropic two parts.

        Anthropic caches up to the breakpoint on the first part, so the stable
        guidance and taxonomy are their own part; the two parts concatenate to
        exactly the string the other providers get.
        """
        if self.settings.CLASSIFY_PROVIDER != "anthropic":
            return self._build_user_message(text, taxonomy, truncation_note)
        stable, per_document = self._build_user_parts(text, taxonomy, truncation_note)
        return [
            {"type": "text", "text": stable, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": per_document},
        ]

    def _build_user_message(
        self,
        text: str,
        taxonomy: TaxonomyContext,
        truncation_note: str | None,
    ) -> str:
        return "".join(self._build_user_parts(text, taxonomy, truncation_note))

    def _build_user_parts(
        self,
        text: str,
        taxonomy: TaxonomyContext,
        truncation_note: str | None,
    ) -> tuple[str, str]:
        """Return the stable prefix and the per-document suffix of the message.

        The prefix is byte-identical for every document in a batch, so a prompt
        cache can key on it; nothing per-document goes there. The suffix starts
        with the separator, so the two concatenate to the whole message.
        """
        stable = f"{self._tag_limit_guidance()}\n\n{self._taxonomy_block(taxonomy)}"

        # The transcription goes last, inside a fresh nonce fence so untrusted
        # text cannot forge the boundary or pass as an instruction; the nonce is
        # made after the content exists, so the content cannot contain it.
        per_document: list[str] = []
        if truncation_note:
            per_document.append(truncation_note)
        fence = build_data_fence(label=DOCUMENT_FENCE_LABEL)
        per_document.append(fence.wrap(text))

        return stable, "\n\n" + "\n\n".join(per_document)

    def _answering_model(self, response: ChatCompletion, requested: str) -> str:
        """The model that answered; on Anthropic a refusal fallback may differ."""
        answered = getattr(response, "model", None)
        if self._provider == "anthropic" and isinstance(answered, str) and answered:
            return _base_id(answered)
        return requested

    def _tag_limit_guidance(self) -> str:
        """Return the stable tag-count instruction for the cacheable prefix."""
        if self.settings.CLASSIFY_TAG_LIMIT == 0:
            return (
                "Tag limit: return no optional tags. Required tags (year, "
                "country, model, error) are added automatically."
            )
        return (
            f"Tag limit: return no more than {self.settings.CLASSIFY_TAG_LIMIT} "
            "optional tags. Required tags (year, country, model, error) are "
            "added automatically."
        )

    def _taxonomy_block(self, taxonomy: TaxonomyContext) -> str:
        """Return the stable taxonomy lists for the cacheable prefix.

        With a positive ``CLASSIFY_TAXONOMY_LIMIT`` the lists are truncated, so a
        note tells the model to give the right name even when it is not shown.
        """
        limit = self.settings.CLASSIFY_TAXONOMY_LIMIT
        cap_note = (
            f"\n\nNote: each list above shows only the {limit} most-used names — "
            "the archive may contain more. If the right one is not shown, give "
            "the correct name anyway; it will be reused or created."
            if limit > 0
            else ""
        )
        return (
            f"{TAXONOMY_DATA_NOTE}\n\n"
            "Existing correspondents (prefer these when possible):\n"
            f"{json.dumps(taxonomy.correspondents, ensure_ascii=True)}\n\n"
            "Existing document types (prefer these when possible):\n"
            f"{json.dumps(taxonomy.document_types, ensure_ascii=True)}\n\n"
            "Existing tags (prefer these when possible):\n"
            f"{json.dumps(taxonomy.tags, ensure_ascii=True)}"
            f"{cap_note}"
        )

    def _build_params(
        self, model: str, messages: list[dict[str, object]]
    ) -> dict[str, object]:
        """Build the chat-completion params, always requesting temperature.

        ``reasoning_effort`` and ``response_format`` go to OpenAI and Anthropic
        (the latter's adapter translates them); ``service_tier`` is OpenAI-only.
        Ollama gets none of them, rather than costing a rejected round-trip for
        the compat layer to discover.
        """
        params: dict[str, object] = {
            "model": model,
            "messages": messages,
            "timeout": self.settings.REQUEST_TIMEOUT,
            "temperature": DEFAULT_CLASSIFY_TEMPERATURE,
        }
        if self.settings.CLASSIFY_PROVIDER in ("openai", "anthropic"):
            params["reasoning_effort"] = self.settings.CLASSIFY_REASONING_EFFORT
            params["response_format"] = {
                "type": "json_schema",
                "json_schema": CLASSIFICATION_JSON_SCHEMA,
            }
        if self.settings.CLASSIFY_PROVIDER == "openai":
            params.update(
                service_tier_params(
                    flex_enabled=self.settings.OPENAI_FLEX_TIER,
                    request_timeout=self.settings.REQUEST_TIMEOUT,
                )
            )
        if self.settings.CLASSIFY_MAX_TOKENS > 0:
            params["max_tokens"] = self.settings.CLASSIFY_MAX_TOKENS
        return params
