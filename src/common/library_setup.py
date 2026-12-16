"""One-shot third-party library configuration (OpenAI SDK, Pillow, httpx2).

Builds the per-provider chat clients in :mod:`common.llm`; embeddings build
their own. Safe to re-run on every config hot-reload: previous clients are
closed and one ``atexit`` hook is rewired, so nothing accumulates.
"""

from __future__ import annotations

import atexit
import ssl
import threading
from typing import TYPE_CHECKING

import anthropic
import httpx2
import openai
from PIL import Image

from .anthropic_chat import build_anthropic_client
from .llm import set_chat_client
from .tls import openai_ssl_context, self_hosted_ssl_context

if TYPE_CHECKING:
    from .config import Settings

# Pillow's decompression-bomb cap: it warns above this many pixels and refuses
# to decode above twice it; the OCR image converter refuses above it, and also
# above a decoded-size cap that a colour image reaches first. 250 MP clears every
# real document (A0 at 400 DPI is ~248 MP, large phone photos ~200 MP) while
# keeping Pillow's bomb checks — several of its CVE fixes rely on them — live
# for untrusted uploads.
_MAX_IMAGE_PIXELS = 250_000_000


# The clients to close on reload and at exit: the httpx2 client of each OpenAI
# SDK slot, and the Anthropic client itself (closing it closes its httpx2 client).
_active_http_clients: list[httpx2.Client | anthropic.Anthropic] = []
_atexit_registered = False
# Serialises the close-then-replace pair so two concurrent re-init calls cannot
# lose a close. Process startup is single-threaded; this matters only on the
# hot-reload path the search server may take from its threadpool.
_setup_lock = threading.Lock()

# Ollama ignores the API key, but the SDK requires a non-empty string.
_OLLAMA_PLACEHOLDER_API_KEY = "dummy"

_STEP_PROVIDER_SETTINGS = (
    "OCR_PROVIDER",
    "CLASSIFY_PROVIDER",
    "SEARCH_PLANNER_PROVIDER",
    "SEARCH_JUDGE_PROVIDER",
    "SEARCH_ANSWER_PROVIDER",
    "SEARCH_READER_PROVIDER",
    "SEARCH_NOTES_PROVIDER",
)


def _close_active_http_clients() -> None:
    """Close every currently active httpx2 client; also the ``atexit`` hook."""
    global _active_http_clients
    clients = _active_http_clients
    _active_http_clients = []
    for client in clients:
        client.close()


def _build_provider_client(
    *, api_key: str, base_url: str | None, timeout: int, verify: ssl.SSLContext
) -> tuple[openai.OpenAI, httpx2.Client]:
    """Build one provider's chat client and its dedicated httpx2 client.

    ``trust_env=False`` ignores proxy env vars, often set unintentionally in
    containers; *verify* must therefore be built with ``trust_env=False`` too.
    The timeout makes a hung provider fail fast into the fallback path instead
    of blocking on the SDK's ~600 s default.
    """
    http_client = httpx2.Client(trust_env=False, verify=verify)
    client = openai.OpenAI(
        api_key=api_key,
        base_url=base_url,
        http_client=http_client,
        timeout=timeout,
        # The SDK retries silently and would multiply our own logged retries.
        max_retries=0,
    )
    return client, http_client


def setup_libraries(settings: Settings) -> None:
    """Configure Pillow and build the per-provider chat client registry.

    The OpenAI client is built when ``OPENAI_API_KEY`` is set, the Ollama
    client when ``OLLAMA_BASE_URL`` is set, and the Anthropic client when a
    step runs on anthropic and ``ANTHROPIC_API_KEY`` is set; any other slot is
    cleared.
    """
    Image.MAX_IMAGE_PIXELS = _MAX_IMAGE_PIXELS

    global _active_http_clients, _atexit_registered
    with _setup_lock:
        _close_active_http_clients()

        if not _atexit_registered:
            atexit.register(_close_active_http_clients)
            _atexit_registered = True

        new_http_clients: list[httpx2.Client | anthropic.Anthropic] = []

        if settings.OPENAI_API_KEY:
            client, http_client = _build_provider_client(
                api_key=settings.OPENAI_API_KEY,
                base_url=None,
                timeout=settings.REQUEST_TIMEOUT,
                verify=openai_ssl_context(trust_env=False),
            )
            set_chat_client("openai", client)
            new_http_clients.append(http_client)
        else:
            set_chat_client("openai", None)

        if settings.OLLAMA_BASE_URL:
            client, http_client = _build_provider_client(
                api_key=_OLLAMA_PLACEHOLDER_API_KEY,
                base_url=settings.OLLAMA_BASE_URL,
                timeout=settings.REQUEST_TIMEOUT,
                verify=self_hosted_ssl_context(
                    settings.SELF_HOSTED_TLS_MIN_VERSION, trust_env=False
                ),
            )
            set_chat_client("ollama", client)
            new_http_clients.append(http_client)
        else:
            set_chat_client("ollama", None)

        uses_anthropic = any(
            getattr(settings, key) == "anthropic" for key in _STEP_PROVIDER_SETTINGS
        )
        if uses_anthropic and settings.ANTHROPIC_API_KEY:
            anthropic_client = build_anthropic_client(
                settings.ANTHROPIC_API_KEY, timeout=settings.REQUEST_TIMEOUT
            )
            set_chat_client("anthropic", anthropic_client)
            new_http_clients.append(anthropic_client)
        else:
            set_chat_client("anthropic", None)

        _active_http_clients = new_http_clients
