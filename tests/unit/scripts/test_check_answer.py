"""Tests for scripts/check_answer.py: each check runs on the provider it names."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

from common.config import build_settings_lenient

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_script() -> ModuleType:
    # scripts/ is not a package and not on sys.path, so load the file directly.
    path = _REPO_ROOT / "scripts" / "check_answer.py"
    spec = importlib.util.spec_from_file_location("check_answer", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


check = _load_script()


def _settings(env: dict[str, str], provider: str):
    return build_settings_lenient(check.settings_source(env, provider))[0]


def test_a_claude_check_answers_on_claude_whatever_the_env_routes() -> None:
    env = {
        "LLM_PROVIDER": "openai",
        "SEARCH_ANSWER_PROVIDER": "openai",
        "SEARCH_ANSWER_MODEL": "gpt-6.1-terra",
        "CLASSIFY_MODELS": "gpt-6-luna",
    }

    settings = _settings(env, "anthropic")

    assert settings.SEARCH_ANSWER_PROVIDER == "anthropic"
    assert settings.SEARCH_ANSWER_MODEL.startswith("claude-")
    assert all(model.startswith("claude-") for model in settings.CLASSIFY_MODELS)


def test_an_answer_model_set_for_the_checked_provider_is_kept() -> None:
    env = {
        "SEARCH_ANSWER_PROVIDER": "anthropic",
        "SEARCH_ANSWER_MODEL": "claude-sonnet-5-5",
    }

    assert _settings(env, "anthropic").SEARCH_ANSWER_MODEL == "claude-sonnet-5-5"
