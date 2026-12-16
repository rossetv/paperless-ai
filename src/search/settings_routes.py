"""Admin-only Settings router: view, change and test the configuration.

- ``GET  /api/settings``                 — every config key and its state.
- ``PUT  /api/settings``                 — apply configuration changes.
- ``POST /api/settings/test-connection`` — probe Paperless, OpenAI, Anthropic
  or Ollama.
- ``GET  /api/settings/providers``       — each provider's defaults and models.

Saving bumps ``config_version``, so every process hot-loads the change.
Secret values are masked unless the caller passes ``?reveal=true``; the mask
only guards against shoulder-surfing (an admin can always reveal them), and each
reveal is audit-logged. Encryption at rest is :mod:`appdb.config`'s concern:
this router only ever sees plaintext.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Literal

import anthropic
import httpx
import httpx2
import openai
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from appdb import config as config_store
from appdb.config import BLANK_IS_A_VALUE
from appdb.connection import transaction
from common.anthropic_chat import build_anthropic_client
from common.config import (
    REINDEX_KEYS,
    SECRET_KEYS,
    Settings,
    build_settings,
    check_url_transport,
    default_efforts_for,
    default_models_for,
)
from common.paperless import PaperlessClient
from common.redaction import describe_error
from common.tls import openai_ssl_context, self_hosted_ssl_context
from search.deps import get_app_db, require_admin
from search.index_sentinel import request_index_rebuild
from search.pricing import ModelPrice
from search.pricing_book import get_current_price_book
from search.sessions import CurrentUser
from search.settings_service import (
    reindex_required,
    validate_change_set,
    view_settings,
)
from search.wire import (
    SettingItemResponse,
    SettingsResponse,
    TestConnectionRequest,
    TestConnectionResponse,
    UpdateSettingsRequest,
)
from search.wire.settings import (
    EmbeddingModelResponse,
    ProviderCatalogueResponse,
    ProviderModelResponse,
    ProvidersResponse,
    ProviderStepDefaults,
    ReaderStepResponse,
    StepModelResponse,
    StepModelsResponse,
)

log = structlog.get_logger(__name__)

# Bounds the Anthropic key check and model listing, so a hung endpoint cannot
# pin a threadpool worker.
_ANTHROPIC_PROBE_TIMEOUT = 10.0

# How long the models an Anthropic key can list are kept, and how long a failed
# listing is remembered so a bad key does not cost a request per page load.
_ANTHROPIC_LIST_TTL = 600.0
_ANTHROPIC_LIST_FAILURE_TTL = 60.0

# The current generation, newest tier first; the rest of the catalogue is
# whatever else the saved key can list.
_ANTHROPIC_CURRENT_MODELS = (
    ("claude-fable-5-2", "Claude Fable 5.2"),
    ("claude-opus-5-5", "Claude Opus 5.5"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
    ("claude-haiku-5-5", "Claude Haiku 5.5"),
)

# The settings that name the models the jobs run on; the first two are lists.
_JOB_MODEL_KEYS = (
    "OCR_MODELS",
    "CLASSIFY_MODELS",
    "SEARCH_ANSWER_MODEL",
)

# Cheapest first, as the Settings screen has always offered them.
_OPENAI_MODELS = ("gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-sol")

# The search index models each provider is known to offer, with the vector
# width each produces; the first is what a switch to that provider picks.
_EMBEDDING_MODELS: dict[str, tuple[tuple[str, int], ...]] = {
    "openai": (("text-embedding-3-small", 1536), ("text-embedding-3-large", 3072)),
    "ollama": (("nomic-embed-text", 768),),
}
_KNOWN_EMBEDDING_WIDTHS = {
    model_id: width
    for models in _EMBEDDING_MODELS.values()
    for model_id, width in models
}

# How long an Ollama server's model list is kept, and a failure remembered. The
# list is asked for with a short timeout, as it holds up the Settings page.
_OLLAMA_LIST_TTL = 60.0
_OLLAMA_LIST_FAILURE_TTL = 30.0
_OLLAMA_LIST_TIMEOUT = 3.0
# All the per-model tool checks share this one deadline; a check not back by then
# is unknown. Each result, unknown included, is remembered so a host that hangs is
# not asked again for every model on every refresh.
_OLLAMA_SHOW_DEADLINE = 5.0
_OLLAMA_SHOW_TTL = 600.0
_OLLAMA_SHOW_WORKERS = 8

# The placeholder shown instead of a secret value when it is not revealed.
# A fixed non-empty string so the UI can tell "set but hidden" from "unset".
_SECRET_MASK = "********"


async def _settings_body(
    request: Request, _admin: CurrentUser = Depends(require_admin)
) -> UpdateSettingsRequest:
    """Parse the settings update, only once the caller is known to be an admin.

    A body parameter would be read before any dependency runs, so anyone could
    make the server hold a body as large as this route allows. Failures are
    422s shaped like FastAPI's own, minus ``input``: the body may hold secrets.
    """

    def refuse(error_type: str, msg: str, loc: tuple[str | int, ...] = ("body",)):
        return RequestValidationError([{"type": error_type, "loc": loc, "msg": msg}])

    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";")[0].strip().lower()
    if (
        media_type
        and media_type != "application/json"
        and not media_type.endswith("+json")
    ):
        raise refuse("model_attributes_type", "Input should be a valid dictionary")
    raw = await request.body()
    if not raw:
        raise refuse("missing", "Field required")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        pos = exc.pos if isinstance(exc, json.JSONDecodeError) else 0
        raise refuse("json_invalid", "JSON decode error", ("body", pos)) from exc
    try:
        return UpdateSettingsRequest.model_validate(payload)
    except ValidationError as exc:
        errors = exc.errors(include_url=False, include_input=False)
        raise RequestValidationError(
            [{**error, "loc": ("body", *error["loc"])} for error in errors]
        ) from exc


class _ReindexScheduleError(Exception):
    """Scheduling the index rebuild failed mid-save.

    Raised inside the config-write transaction so it rolls back: a re-index
    key must never persist without its rebuild scheduled. Becomes a 503.
    """


def build_settings_router(settings: Settings) -> APIRouter:
    """Build the admin Settings router.

    Only *settings* is closed over: its ``INDEX_DB_PATH`` is where a
    re-index-forcing save drops the rebuild sentinel, and it never changes at
    runtime.
    """
    router = APIRouter()

    @router.get("/api/settings")
    def get_settings(
        reveal: bool = False,
        app_db: sqlite3.Connection = Depends(get_app_db),
        admin: CurrentUser = Depends(require_admin),
    ) -> SettingsResponse:
        """Return every config key with its effective value, source and flags.

        Secret values are masked unless *reveal* is true.
        """
        return _read_settings(app_db, reveal=reveal, admin=admin)

    @router.put("/api/settings", dependencies=[Depends(require_admin)])
    def put_settings(
        body: UpdateSettingsRequest = Depends(_settings_body),
        app_db: sqlite3.Connection = Depends(get_app_db),
    ) -> SettingsResponse:
        """Validate and apply configuration changes.

        400 (table untouched) when a key is unknown, a value is invalid, or a
        secret carries the masked placeholder. Returns the full re-read list.
        """
        return _put_settings(body, app_db, settings)

    @router.post(
        "/api/settings/test-connection",
        dependencies=[Depends(require_admin)],
    )
    def test_connection(
        body: TestConnectionRequest,
        app_db: sqlite3.Connection = Depends(get_app_db),
    ) -> TestConnectionResponse:
        """Probe the service named in the request with the given credentials."""
        return _test_connection(body, app_db)

    @router.get("/api/settings/providers", dependencies=[Depends(require_admin)])
    def get_providers(
        app_db: sqlite3.Connection = Depends(get_app_db),
    ) -> ProvidersResponse:
        """Return each provider's step defaults and the models it offers."""
        return _providers(app_db)

    return router


def _read_settings(
    app_db: sqlite3.Connection,
    *,
    reveal: bool,
    admin: CurrentUser | None = None,
    reindex_triggered: bool = False,
) -> SettingsResponse:
    """Build the settings list from the config table and the environment.

    Shared by GET and the PUT response. A reveal with *admin* supplied emits a
    ``search.settings_revealed`` audit event naming the unmasked keys.
    """
    config_table = config_store.get_all(app_db)

    items: list[SettingItemResponse] = []
    revealed_keys: list[str] = []
    for view in view_settings(config_table=config_table, environ=os.environ):
        value = view.effective_value
        if view.is_secret and isinstance(value, str) and not value.strip():
            # A cleared secret is not set; masking it would show a key that is gone.
            value = None
        elif view.is_secret and value is not None:
            if reveal:
                revealed_keys.append(view.key)
            else:
                value = _SECRET_MASK
        items.append(
            SettingItemResponse(
                key=view.key,
                value=value,
                source=view.source,
                is_secret=view.is_secret,
                requires_reindex=view.key in REINDEX_KEYS,
                # A secret's coded default is absent or a placeholder.
                default_value=view.default_value if not view.is_secret else None,
            )
        )
    if reveal and admin is not None and revealed_keys:
        # Log only the keys, never the secret values.
        log.warning(
            "search.settings_revealed",
            username=admin.username,
            keys=sorted(revealed_keys),
        )
    return SettingsResponse(settings=items, reindex_triggered=reindex_triggered)


def _put_settings(
    body: UpdateSettingsRequest, app_db: sqlite3.Connection, settings: Settings
) -> SettingsResponse:
    """Validate and persist a change set; return the re-read settings list.

    A change to a re-index key (embedding model or chunking) schedules a full
    index rebuild, because old and new vectors cannot coexist.

    The mask (``********``) is never accepted as a secret value: the frontend
    omits an unchanged secret, but a buggy or hostile client could post it.
    """
    masked_secrets = [
        key
        for key, val in body.changes.items()
        if key in SECRET_KEYS and val == _SECRET_MASK
    ]
    if masked_secrets:
        raise HTTPException(
            status_code=400,
            detail=(
                "the masked placeholder is not a valid secret value: "
                + ", ".join(sorted(masked_secrets))
            ),
        )

    # Read, validate and write inside one BEGIN IMMEDIATE so validation sees
    # the snapshot the write commits against. Otherwise two concurrent saves
    # could combine into an invalid state (e.g. CHUNK_OVERLAP > CHUNK_SIZE
    # after one changes the size and the other the overlap).
    reindex_triggered = False
    try:
        with transaction(app_db):
            config_table = config_store.get_all(app_db)
            try:
                changed = validate_change_set(
                    changes=body.changes,
                    config_table=config_table,
                    environ=os.environ,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

            # A re-index key change makes every vector stale (one
            # mismatched-width row breaks every vector search). Drop the
            # rebuild sentinel before committing, so the new value can never
            # persist without its wipe scheduled; the indexer does the wipe.
            if changed and reindex_required(
                changes=body.changes,
                config_table=config_table,
                environ=os.environ,
            ):
                try:
                    request_index_rebuild(settings.INDEX_DB_PATH)
                except OSError as exc:
                    log.error(
                        "search.settings_reindex_trigger_failed",
                        error=str(exc),
                        error_type=type(exc).__name__,
                    )
                    # Raising here rolls the config change back.
                    raise _ReindexScheduleError from exc
                reindex_triggered = True

            if changed:
                # SQLite forbids a nested BEGIN, hence the in-transaction
                # variant; it also bumps config_version.
                config_store.set_many_in_transaction(
                    app_db, {k: body.changes[k] for k in changed}
                )
    except _ReindexScheduleError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                "Could not schedule the index rebuild required by this change; "
                "the configuration was not saved. Check the index data "
                "directory is writable and retry."
            ),
        ) from exc

    log.info(
        "search.settings_updated",
        changed_count=len(changed),
        requires_reindex=reindex_triggered,
        reindex_triggered=reindex_triggered,
    )
    return _read_settings(app_db, reveal=False, reindex_triggered=reindex_triggered)


def _probe_openai(probe_settings: Settings) -> None:
    """Check the OpenAI key by calling ``models.list()``, the cheapest call.

    Raises an :exc:`openai.APIError` subclass on failure. Both the SDK and its
    ``httpx2`` client are bounded by ``REQUEST_TIMEOUT``: the SDK's default
    600s read timeout would let a hung endpoint pin a threadpool worker.
    """
    client = openai.OpenAI(
        api_key=probe_settings.OPENAI_API_KEY,
        http_client=httpx2.Client(
            trust_env=False,
            timeout=probe_settings.REQUEST_TIMEOUT,
            verify=openai_ssl_context(trust_env=False),
        ),
        timeout=probe_settings.REQUEST_TIMEOUT,
    )
    try:
        client.models.list()
    finally:
        client.close()


def _probe_ollama(probe_settings: Settings) -> None:
    """Check that the Ollama server answers ``GET {base_url}/models``.

    Ollama returns 404 for the bare ``/v1/`` base URL, so ``/models`` is the
    liveness check. Raises :exc:`httpx.HTTPError` or :exc:`OSError` on failure.
    """
    base_url = (probe_settings.OLLAMA_BASE_URL or "").rstrip("/")
    models_url = f"{base_url}/models"
    verify = self_hosted_ssl_context(
        probe_settings.SELF_HOSTED_TLS_MIN_VERSION, trust_env=False
    )
    with httpx.Client(trust_env=False, verify=verify) as client:
        client.get(models_url, timeout=10).raise_for_status()


def _probe_anthropic(api_key: str) -> None:
    """Check the Anthropic key by listing one model, the cheapest call.

    Raises an :exc:`anthropic.APIError` subclass on failure.
    """
    client = build_anthropic_client(api_key, timeout=_ANTHROPIC_PROBE_TIMEOUT)
    try:
        client.models.list(limit=1)
    finally:
        client.close()


def _describe_probe_failure(exc: Exception, service: str) -> str:
    """Say in plain words why a probe of *service* failed, without the SDK text.

    A provider's own error message can echo the key it was sent, so only the
    error's class and status ever leave the server.
    """
    if isinstance(exc, openai.AuthenticationError | anthropic.AuthenticationError):
        return f"{service} rejected the API key. Check that the key is correct."
    if isinstance(
        exc,
        openai.APIConnectionError
        | anthropic.APIConnectionError
        | httpx.TransportError
        | OSError,
    ):
        return f"Could not reach {service}. Check the address and your network."
    status = getattr(exc, "status_code", None)
    code = f" ({status})" if isinstance(status, int) else ""
    return f"{service} answered with an error{code}. Check the settings and try again."


def _test_connection(
    body: TestConnectionRequest, app_db: sqlite3.Connection
) -> TestConnectionResponse:
    """Probe ``body.service`` with the stored config plus any request overrides.

    Always returns 200; a failure is ``ok=False``. Only the Paperless probe
    fills ``document_count``.
    """
    config_table = config_store.get_all(app_db)
    # A blank env value is unset (compose passes unset secrets as "").
    merged = {k: v for k, v in os.environ.items() if v.strip() or k in BLANK_IS_A_VALUE}
    merged.update(config_table)
    # An empty override means "keep the stored value".
    if body.paperless_url:
        merged["PAPERLESS_URL"] = body.paperless_url
    if body.paperless_token:
        merged["PAPERLESS_TOKEN"] = body.paperless_token
    if body.openai_api_key:
        merged["OPENAI_API_KEY"] = body.openai_api_key
    if body.anthropic_api_key:
        merged["ANTHROPIC_API_KEY"] = body.anthropic_api_key
    if body.ollama_base_url:
        merged["OLLAMA_BASE_URL"] = body.ollama_base_url
    if body.allow_insecure_http is not None:
        merged["ALLOW_INSECURE_HTTP"] = "true" if body.allow_insecure_http else "false"
    # build_settings requires every SECRET_KEY; fill the missing ones so
    # validation passes whichever service is probed.
    _SENTINEL = "__test_connection_placeholder__"
    for req in SECRET_KEYS:
        merged.setdefault(req, _SENTINEL)

    # Check the merged dict, not the built Settings: build_settings discards
    # values by LLM_PROVIDER (OLLAMA_BASE_URL is None when it is openai).
    if body.service == "openai":
        effective_key = merged.get("OPENAI_API_KEY", "")
        if not effective_key or effective_key == _SENTINEL:
            return TestConnectionResponse(
                ok=False,
                document_count=0,
                detail="OpenAI is not configured. Add its API key first.",
            )

    if body.service == "anthropic":
        effective_key = merged.get("ANTHROPIC_API_KEY", "")
        if not effective_key or effective_key == _SENTINEL:
            return TestConnectionResponse(
                ok=False,
                document_count=0,
                detail="Anthropic is not configured. Add its API key first.",
            )

    if body.service == "ollama":
        effective_url = merged.get("OLLAMA_BASE_URL", "")
        if not effective_url or effective_url == _SENTINEL:
            return TestConnectionResponse(
                ok=False,
                document_count=0,
                detail="Ollama is not configured. Add its address first.",
            )
        # build_settings skips this URL while no step uses Ollama, but the
        # probe still connects to it.
        try:
            check_url_transport(merged, "OLLAMA_BASE_URL")
        except ValueError as exc:
            return TestConnectionResponse(ok=False, document_count=0, detail=str(exc))

    try:
        probe_settings = build_settings(merged)
    except ValueError as exc:
        return TestConnectionResponse(ok=False, document_count=0, detail=str(exc))

    if body.service == "openai":
        try:
            _probe_openai(probe_settings)
        except Exception as exc:
            return TestConnectionResponse(
                ok=False,
                document_count=0,
                detail=_describe_probe_failure(exc, "OpenAI"),
            )
        return TestConnectionResponse(
            ok=True, document_count=0, detail="Connected to OpenAI successfully."
        )

    if body.service == "anthropic":
        try:
            _probe_anthropic(probe_settings.ANTHROPIC_API_KEY)
        except Exception as exc:
            return TestConnectionResponse(
                ok=False,
                document_count=0,
                detail=_describe_probe_failure(exc, "Anthropic"),
            )
        return TestConnectionResponse(
            ok=True, document_count=0, detail="Connected to Anthropic successfully."
        )

    if body.service == "ollama":
        try:
            _probe_ollama(probe_settings)
        except Exception as exc:
            return TestConnectionResponse(
                ok=False,
                document_count=0,
                detail=_describe_probe_failure(exc, "Ollama"),
            )
        return TestConnectionResponse(
            ok=True, document_count=0, detail="Connected to Ollama successfully."
        )

    client = PaperlessClient(probe_settings)
    try:
        count = client.count_documents()
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (401, 403):
            detail = f"Paperless rejected the access token ({status}). Check the token."
        else:
            detail = (
                f"Paperless answered with an error ({status}). "
                "Check the address and that Paperless is running."
            )
        return TestConnectionResponse(ok=False, document_count=0, detail=detail)
    except (httpx.RequestError, OSError):
        return TestConnectionResponse(
            ok=False,
            document_count=0,
            detail="Could not reach Paperless. Check the address and your network.",
        )
    except (ValueError, KeyError, TypeError):
        # A 200 that is not Paperless's JSON (a login page, a proxy) lands here.
        return TestConnectionResponse(
            ok=False,
            document_count=0,
            detail=(
                "Paperless answered, but not in the expected way. "
                "Check that the address points at Paperless itself."
            ),
        )
    finally:
        client.close()

    return TestConnectionResponse(
        ok=True,
        document_count=count,
        detail="Connected to Paperless successfully.",
    )


# (key fingerprint, expiry on the monotonic clock, listed (id, label) pairs).
# Only a hash of the key is kept, so a changed key invalidates the entry.
_anthropic_list_cache: tuple[str, float, list[tuple[str, str]]] | None = None
_anthropic_list_lock = threading.Lock()


def _list_anthropic_models(api_key: str) -> list[tuple[str, str]]:
    """Return ``(id, display name)`` for the models *api_key* can list."""
    client = build_anthropic_client(api_key, timeout=_ANTHROPIC_PROBE_TIMEOUT)
    try:
        page = client.models.list(limit=100)
        return [(model.id, model.display_name or model.id) for model in page.data]
    finally:
        client.close()


def _listed_anthropic_models(api_key: str) -> list[tuple[str, str]]:
    """Return the models *api_key* lists, cached; empty with no key or on failure."""
    global _anthropic_list_cache  # noqa: PLW0603
    if not api_key:
        return []
    fingerprint = hashlib.sha256(api_key.encode()).hexdigest()
    with _anthropic_list_lock:
        cached = _anthropic_list_cache
        if cached and cached[0] == fingerprint and time.monotonic() < cached[1]:
            return cached[2]
        try:
            listed = _list_anthropic_models(api_key)
            ttl = _ANTHROPIC_LIST_TTL
        except Exception as exc:
            log.warning(
                "search.settings_anthropic_models_unavailable",
                error=describe_error(exc),
            )
            listed = []
            ttl = _ANTHROPIC_LIST_FAILURE_TTL
        _anthropic_list_cache = (fingerprint, time.monotonic() + ttl, listed)
        return listed


def _model_entry(
    model_id: str,
    label: str,
    prices: dict[str, ModelPrice],
    *,
    current: bool,
    can_answer: bool | None = None,
) -> ProviderModelResponse:
    price = prices.get(model_id)
    return ProviderModelResponse(
        id=model_id,
        label=label,
        input_per_mtok=price.input_per_mtok if price else None,
        output_per_mtok=price.output_per_mtok if price else None,
        cache_read_per_mtok=price.cache_read_per_mtok if price else None,
        current=current,
        can_answer=can_answer,
    )


def _provider_defaults(
    provider: Literal["openai", "anthropic", "ollama"],
) -> ProviderStepDefaults:
    models = default_models_for(provider)
    efforts = default_efforts_for(provider)
    return ProviderStepDefaults(
        ocr=StepModelsResponse(models=models.ocr_models, effort=efforts.ocr),
        classify=StepModelsResponse(
            models=models.classify_models, effort=efforts.classify
        ),
        planner=StepModelResponse(model=models.planner_model, effort=efforts.planner),
        judge=StepModelResponse(model=models.judge_model, effort=efforts.judge),
        reader=ReaderStepResponse(model=models.reader_model),
        notes=ReaderStepResponse(model=models.notes_model),
        answer=StepModelResponse(model=models.answer_model, effort=efforts.answer),
    )


def _fetch_ollama_models(merged: dict[str, str]) -> dict[str, bool | None]:
    """Return the models ``GET {OLLAMA_BASE_URL}/models`` lists, each with whether
    Ollama says it can call tools (``None`` when it could not be asked).

    Raises :exc:`httpx.HTTPError`, :exc:`OSError` or :exc:`ValueError` when the
    list itself cannot be read.
    """
    check_url_transport(merged, "OLLAMA_BASE_URL")
    base_url = merged["OLLAMA_BASE_URL"].strip().rstrip("/")
    verify = self_hosted_ssl_context(
        merged.get("SELF_HOSTED_TLS_MIN_VERSION") or "1.2", trust_env=False
    )
    with httpx.Client(trust_env=False, verify=verify) as client:
        response = client.get(f"{base_url}/models", timeout=_OLLAMA_LIST_TIMEOUT)
        response.raise_for_status()
        data = response.json().get("data", [])
        ids = [
            entry["id"]
            for entry in data
            if isinstance(entry, dict) and isinstance(entry.get("id"), str)
        ]
        native = base_url.removesuffix("/v1")
        checked = [model_id for model_id in ids if not _is_embedding_model(model_id)]
        tools = _ollama_tool_support(client, native, checked)
        return {model_id: tools.get(model_id) for model_id in ids}


def _ollama_tool_support(
    client: httpx.Client, native_url: str, model_ids: list[str]
) -> dict[str, bool | None]:
    """Tool support per model: remembered results, the rest checked together
    within one deadline (a check that does not finish is unknown)."""
    now = time.monotonic()
    found: dict[str, bool | None] = {}
    todo = []
    for model_id in model_ids:
        cached = _ollama_tools_cache.get((native_url, model_id))
        if cached and now < cached[0]:
            found[model_id] = cached[1]
        else:
            todo.append(model_id)
    if todo:
        pool = ThreadPoolExecutor(max_workers=min(len(todo), _OLLAMA_SHOW_WORKERS))
        futures = {
            model_id: pool.submit(_ollama_can_call_tools, client, native_url, model_id)
            for model_id in todo
        }
        wait(futures.values(), timeout=_OLLAMA_SHOW_DEADLINE)
        pool.shutdown(wait=False, cancel_futures=True)
        expiry = time.monotonic() + _OLLAMA_SHOW_TTL
        for model_id, future in futures.items():
            done = future.done() and future.exception() is None
            result = future.result() if done else None
            found[model_id] = result
            _ollama_tools_cache[(native_url, model_id)] = (expiry, result)
    return found


def _ollama_can_call_tools(
    client: httpx.Client, native_url: str, model_id: str
) -> bool | None:
    """Whether Ollama's ``/api/show`` lists the ``tools`` capability; ``None`` if unknown."""
    try:
        response = client.post(
            f"{native_url}/api/show",
            json={"model": model_id},
            timeout=_OLLAMA_LIST_TIMEOUT,
        )
        response.raise_for_status()
        capabilities = response.json().get("capabilities")
    except (httpx.HTTPError, ValueError):
        return None
    if not isinstance(capabilities, list):
        return None
    return "tools" in capabilities


# (address, model) -> (expiry on the monotonic clock, tool support).
_ollama_tools_cache: dict[tuple[str, str], tuple[float, bool | None]] = {}

# (address, expiry on the monotonic clock, listed models with their tool support).
_ollama_list_cache: tuple[str, float, dict[str, bool | None]] | None = None
_ollama_list_lock = threading.Lock()


def _listed_ollama_models(merged: dict[str, str]) -> dict[str, bool | None]:
    """Return the models the saved Ollama server lists, cached; empty on failure."""
    global _ollama_list_cache  # noqa: PLW0603
    address = (merged.get("OLLAMA_BASE_URL") or "").strip()
    if not address:
        return {}
    with _ollama_list_lock:
        cached = _ollama_list_cache
        if cached and cached[0] == address and time.monotonic() < cached[1]:
            return cached[2]
        try:
            listed = _fetch_ollama_models(merged)
            ttl = _OLLAMA_LIST_TTL
        except Exception as exc:
            log.info(
                "search.settings_ollama_models_unavailable",
                error=describe_error(exc),
            )
            listed = {}
            ttl = _OLLAMA_LIST_FAILURE_TTL
        _ollama_list_cache = (address, time.monotonic() + ttl, listed)
        return listed


def _is_embedding_model(model_id: str) -> bool:
    # Ollama does not say what a model is for; embedding models name it.
    return "embed" in model_id.lower()


def _embedding_entry(
    model_id: str, dimensions: int | None, prices: dict[str, ModelPrice]
) -> EmbeddingModelResponse:
    price = prices.get(model_id)
    return EmbeddingModelResponse(
        id=model_id,
        label=model_id,
        dimensions=dimensions,
        input_per_mtok=price.input_per_mtok if price else None,
    )


def _embedding_models(
    provider: str, prices: dict[str, ModelPrice], listed: Sequence[str] = ()
) -> list[EmbeddingModelResponse]:
    known = [
        _embedding_entry(model_id, width, prices)
        for model_id, width in _EMBEDDING_MODELS.get(provider, ())
    ]
    known_ids = {entry.id for entry in known}
    return known + [
        _embedding_entry(
            model_id,
            _KNOWN_EMBEDDING_WIDTHS.get(model_id.split(":", 1)[0]),
            prices,
        )
        for model_id in listed
        if _is_embedding_model(model_id) and model_id not in known_ids
    ]


def _embedding_default(provider: str) -> str | None:
    models = _EMBEDDING_MODELS.get(provider)
    return models[0][0] if models else None


def _providers(app_db: sqlite3.Connection) -> ProvidersResponse:
    """Build each provider's defaults and models from the code and the saved keys."""
    prices = get_current_price_book().effective_table()
    config_table = config_store.get_all(app_db)
    merged = {k: v for k, v in os.environ.items() if v.strip() or k in BLANK_IS_A_VALUE}
    merged.update(config_table)
    anthropic_key = (
        config_table.get("ANTHROPIC_API_KEY")
        or os.environ.get("ANTHROPIC_API_KEY")
        or ""
    ).strip()

    listed = _listed_anthropic_models(anthropic_key)
    listed_ids = {model_id for model_id, _ in listed}
    defaults = default_models_for("anthropic")
    recommended = {
        *defaults.ocr_models,
        *defaults.classify_models,
        defaults.planner_model,
        defaults.reader_model,
        defaults.notes_model,
        defaults.answer_model,
    }
    # A model a saved job already runs on keeps its name, listed or not.
    in_use = {
        model_id.strip()
        for key in _JOB_MODEL_KEYS
        for model_id in merged.get(key, "").split(",")
        if model_id.strip()
    }
    # Without a listing (no key, or it failed) the current generation is all
    # there is to offer; with one, a current model the key cannot use is not,
    # unless a switch to Anthropic picks it or a job uses it, which Settings
    # must be able to show.
    anthropic_models = [
        _model_entry(model_id, label, prices, current=True)
        for model_id, label in _ANTHROPIC_CURRENT_MODELS
        if not listed
        or model_id in listed_ids
        or model_id in recommended
        or model_id in in_use
    ]
    current_ids = {model_id for model_id, _ in _ANTHROPIC_CURRENT_MODELS}
    anthropic_models += [
        _model_entry(model_id, label, prices, current=False)
        for model_id, label in listed
        if model_id not in current_ids
    ]
    ollama_listed = _listed_ollama_models(merged)
    ollama_ids = list(ollama_listed)
    return ProvidersResponse(
        providers={
            "openai": ProviderCatalogueResponse(
                defaults=_provider_defaults("openai"),
                models=[
                    _model_entry(model_id, model_id, prices, current=True)
                    for model_id in _OPENAI_MODELS
                ],
                embedding_models=_embedding_models("openai", prices),
                embedding_default=_embedding_default("openai"),
            ),
            "anthropic": ProviderCatalogueResponse(
                defaults=_provider_defaults("anthropic"), models=anthropic_models
            ),
            "ollama": ProviderCatalogueResponse(
                defaults=_provider_defaults("ollama"),
                models=[
                    _model_entry(
                        model_id,
                        model_id,
                        {},
                        current=True,
                        can_answer=ollama_listed[model_id],
                    )
                    for model_id in ollama_ids
                    if not _is_embedding_model(model_id)
                ],
                embedding_models=_embedding_models("ollama", prices, ollama_ids),
                embedding_default=_embedding_default("ollama"),
            ),
        }
    )
