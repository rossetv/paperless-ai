"""Ask the answer model one question over made-up documents, as a search does.

A deploy check that the provider accepts the answer request (its JSON schema
included) and returns an answer with blocks. It runs the app's own synthesiser
on three fictional invoices, so no archive is read and nothing personal is
sent. Each run costs one answer call per provider (a few cents at most).

Settings come from an env file (``KEY=VALUE`` lines, such as the app's own),
which must hold the key of each provider checked. Each check runs the answer
step on the provider it names, with the provider's default model unless the
file sets one for that same provider. It prints the provider and model that
answered, and nothing from the file::

    PYTHONPATH=src python scripts/check_answer.py path/to/.env anthropic openai

Exits 0 when every provider returned a parsed answer with at least one
well-formed block, 1 otherwise.
"""

from __future__ import annotations

import sys
from pathlib import Path

from common.concurrency import llm_limiter
from common.config import build_settings_lenient
from common.library_setup import setup_libraries
from common.llm import LlmCallUsage
from search.blocks import read_blocks
from search.models import Answered, RetrievedChunk
from search.synthesizer import Synthesizer

_INVOICES = (
    (
        1,
        "Invoice INV-1001 from Brightwater Utilities, 2026-01-14. Water supply "
        "for January. Amount due: EUR 42.10.",
    ),
    (
        2,
        "Invoice INV-1002 from Brightwater Utilities, 2026-02-13. Water supply "
        "for February. Amount due: EUR 39.80.",
    ),
    (
        3,
        "Invoice INV-1003 from Brightwater Utilities, 2026-03-15. Water supply "
        "for March. Amount due: EUR 47.25.",
    ),
)
_QUESTION = "Show my Brightwater water invoices in a table, with dates and amounts."


def _read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip("'\"")
    return env


def settings_source(env: dict[str, str], provider: str) -> dict[str, str]:
    """*env* with the answer step, and its fallback models, on *provider*.

    A model the env sets is kept only when the env runs that step on
    *provider* too; otherwise the provider's default model is used.
    """
    llm = env.get("LLM_PROVIDER", "openai").strip().lower()
    steps = {
        "SEARCH_ANSWER_PROVIDER": ("SEARCH_ANSWER_MODEL",),
        "CLASSIFY_PROVIDER": ("CLASSIFY_MODELS",),
    }
    source = dict(env)
    for provider_key, model_keys in steps.items():
        if env.get(provider_key, llm).strip().lower() != provider:
            for key in model_keys:
                source.pop(key, None)
        source[provider_key] = provider
    source["LLM_PROVIDER"] = provider
    return source


def _check(env: dict[str, str], provider: str) -> bool:
    settings, _missing = build_settings_lenient(settings_source(env, provider))
    setup_libraries(settings)
    llm_limiter.init(settings.LLM_MAX_CONCURRENT)
    chunks = [
        RetrievedChunk(
            chunk_id=doc_id, document_id=doc_id, text=text, page_hint=1, rrf_score=0.5
        )
        for doc_id, text in _INVOICES
    ]
    usage: list[LlmCallUsage] = []
    outcome = Synthesizer(settings).synthesise(
        _QUESTION, chunks, mode="final", usage_sink=usage
    )
    used = ", ".join(f"{u.provider} {u.model}" for u in usage) or "no call billed"
    if not isinstance(outcome, Answered):
        print(f"{provider} ({used}): FAIL, no answer ({type(outcome).__name__})")
        return False
    blocks = read_blocks(list(outcome.blocks), [doc_id for doc_id, _ in _INVOICES])
    kinds = ", ".join(str(block["type"]) for block in blocks) or "none"
    ok = outcome.answer_status != "not_found" and bool(blocks)
    print(
        f"{provider} ({used}): {'OK' if ok else 'FAIL'}, "
        f"status={outcome.answer_status}, citations={list(outcome.citations)}, "
        f"blocks={kinds} ({len(outcome.blocks)} written)"
    )
    if outcome.blocks and not blocks:
        for raw in outcome.blocks:
            # Keys and kinds only: the values are the model's text.
            if isinstance(raw, dict):
                print(f"  dropped {raw.get('type')}: {sorted(raw)}")
    return ok


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    env = _read_env(Path(argv[1]))
    providers = argv[2:] or ["anthropic", "openai"]
    results = [_check(env, provider) for provider in providers]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
