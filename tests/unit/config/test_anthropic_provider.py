"""Tests for the ``anthropic`` provider in common.config."""

from __future__ import annotations

import pytest

from common.config import CONFIG_KEYS, SECRET_KEYS, build_settings
from common.config._settings import default_efforts_for, default_models_for

_STEP_KEYS = (
    "OCR_PROVIDER",
    "CLASSIFY_PROVIDER",
    "SEARCH_PLANNER_PROVIDER",
    "SEARCH_JUDGE_PROVIDER",
    "SEARCH_ANSWER_PROVIDER",
)
_KEYED_STEPS = ("OCR_PROVIDER", "CLASSIFY_PROVIDER", "SEARCH_ANSWER_PROVIDER")

_BASE = {"PAPERLESS_TOKEN": "tok", "OPENAI_API_KEY": "sk-openai"}
_ANTHROPIC = {**_BASE, "ANTHROPIC_API_KEY": "sk-ant", "LLM_PROVIDER": "anthropic"}


class TestProviderSelection:
    def test_llm_provider_anthropic_covers_every_step(self) -> None:
        s = build_settings(_ANTHROPIC)
        assert s.LLM_PROVIDER == "anthropic"
        assert [getattr(s, k) for k in _STEP_KEYS] == ["anthropic"] * 5

    @pytest.mark.parametrize("key", [k for k in _STEP_KEYS if "PLANNER" not in k])
    def test_each_step_accepts_anthropic_alone(self, key: str) -> None:
        s = build_settings({**_BASE, "ANTHROPIC_API_KEY": "sk-ant", key: "anthropic"})
        assert getattr(s, key) == "anthropic"
        assert s.LLM_PROVIDER == "openai"

    def test_embeddings_refuse_anthropic_with_a_clear_error(self) -> None:
        with pytest.raises(ValueError, match="EMBEDDING_PROVIDER.*no embeddings"):
            build_settings({**_ANTHROPIC, "EMBEDDING_PROVIDER": "anthropic"})

    def test_unknown_step_provider_is_still_refused(self) -> None:
        with pytest.raises(ValueError, match="OCR_PROVIDER"):
            build_settings({**_BASE, "OCR_PROVIDER": "gemini"})


class TestAnthropicKey:
    def test_key_is_a_secret_and_a_stored_setting(self) -> None:
        assert "ANTHROPIC_API_KEY" in SECRET_KEYS
        assert "ANTHROPIC_API_KEY" in CONFIG_KEYS

    def test_appdb_mirror_matches_the_catalogue(self) -> None:
        from appdb.config import SECRET_KEYS as APPDB_SECRET_KEYS

        assert APPDB_SECRET_KEYS == SECRET_KEYS

    @pytest.mark.parametrize("key", _KEYED_STEPS)
    def test_missing_key_names_the_step_that_needs_it(self, key: str) -> None:
        with pytest.raises(ValueError, match=f"ANTHROPIC_API_KEY.*{key}"):
            build_settings({**_BASE, key: "anthropic"})

    def test_blank_key_counts_as_missing(self) -> None:
        with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
            build_settings({**_ANTHROPIC, "ANTHROPIC_API_KEY": "  "})

    @pytest.mark.parametrize(
        "key",
        ["SEARCH_PLANNER_PROVIDER", "SEARCH_READER_PROVIDER", "SEARCH_NOTES_PROVIDER"],
    )
    def test_a_retired_step_on_a_provider_asks_for_no_key(self, key: str) -> None:
        s = build_settings(
            {"PAPERLESS_TOKEN": "tok", "OPENAI_API_KEY": "k", key: "anthropic"}
        )
        assert s.ANTHROPIC_API_KEY == ""
        env = {
            **_ANTHROPIC,
            "EMBEDDING_PROVIDER": "ollama",
            "OPENAI_API_KEY": "",
            key: "openai",
        }
        assert build_settings(env).OPENAI_API_KEY == ""

    def test_key_is_optional_when_no_step_uses_anthropic(self) -> None:
        assert build_settings(_BASE).ANTHROPIC_API_KEY == ""

    def test_openai_key_is_not_required_for_an_all_anthropic_deployment(self) -> None:
        env = {"PAPERLESS_TOKEN": "tok", "ANTHROPIC_API_KEY": "k"}
        env["LLM_PROVIDER"] = "anthropic"
        env["EMBEDDING_PROVIDER"] = "ollama"
        assert build_settings(env).OPENAI_API_KEY == ""

    def test_openai_key_is_still_required_by_openai_embeddings(self) -> None:
        env = {"PAPERLESS_TOKEN": "tok", "ANTHROPIC_API_KEY": "k"}
        env["LLM_PROVIDER"] = "anthropic"
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            build_settings(env)

    def test_repr_masks_the_key(self) -> None:
        assert "sk-ant" not in repr(build_settings(_ANTHROPIC))


class TestDefaults:
    def test_anthropic_models(self) -> None:
        d = default_models_for("anthropic")
        assert d.ocr_models == ["claude-sonnet-5-5"]
        assert d.classify_models == ["claude-sonnet-5-5"]
        assert d.planner_model == "claude-sonnet-5-5"
        assert d.judge_model == "claude-sonnet-5-5"
        assert d.answer_model == "claude-sonnet-5-5"

    def test_openai_and_ollama_models_are_unchanged(self) -> None:
        o = default_models_for("openai")
        assert (o.ocr_models, o.planner_model, o.judge_model) == (
            ["gpt-6-luna", "gpt-6.1-terra"],
            "gpt-6.1-terra",
            "gpt-6-luna",
        )
        ol = default_models_for("ollama")
        assert (ol.ocr_models, ol.answer_model) == (
            ["gemma3:27b", "gemma3:12b"],
            "gemma3:27b",
        )

    @pytest.mark.parametrize("provider", ["openai", "ollama", "anthropic"])
    def test_effort_defaults(self, provider: str) -> None:
        e = default_efforts_for(provider)  # type: ignore[arg-type]
        assert (e.ocr, e.classify, e.planner, e.judge, e.answer) == (
            "none",
            "low",
            "medium",
            "none",
            "medium",
        )

    def test_a_mixed_deployment_takes_each_steps_own_provider_defaults(self) -> None:
        s = build_settings({**_ANTHROPIC, "SEARCH_ANSWER_PROVIDER": "openai"})
        assert s.OCR_MODELS == ["claude-sonnet-5-5"]
        assert s.SEARCH_PLANNER_MODEL == "claude-sonnet-5-5"
        assert s.SEARCH_JUDGE_MODEL == "claude-sonnet-5-5"
        assert s.SEARCH_ANSWER_MODEL == "gpt-6.1-terra"

    def test_anthropic_answer_defaults_to_sonnet(self) -> None:
        assert build_settings(_ANTHROPIC).SEARCH_ANSWER_MODEL == "claude-sonnet-5-5"

    def test_explicit_models_override_the_provider_default(self) -> None:
        s = build_settings({**_ANTHROPIC, "OCR_MODELS": "m1,m2"})
        assert s.OCR_MODELS == ["m1", "m2"]

    def test_effort_defaults_apply_when_unset(self) -> None:
        s = build_settings(_ANTHROPIC)
        assert (
            s.OCR_REASONING_EFFORT,
            s.CLASSIFY_REASONING_EFFORT,
            s.SEARCH_PLANNER_REASONING_EFFORT,
            s.SEARCH_JUDGE_REASONING_EFFORT,
            s.SEARCH_ANSWER_REASONING_EFFORT,
        ) == ("none", "low", "medium", "none", "medium")


_EFFORT_KEYS = (
    ("OCR_REASONING_EFFORT", "OCR_PROVIDER"),
    ("CLASSIFY_REASONING_EFFORT", "CLASSIFY_PROVIDER"),
    ("SEARCH_ANSWER_REASONING_EFFORT", "SEARCH_ANSWER_PROVIDER"),
)


class TestMaxEffort:
    @pytest.mark.parametrize(("effort_key", "provider_key"), _EFFORT_KEYS)
    def test_max_is_accepted_on_anthropic(
        self, effort_key: str, provider_key: str
    ) -> None:
        s = build_settings({**_ANTHROPIC, effort_key: "MAX"})
        assert getattr(s, effort_key) == "max"

    @pytest.mark.parametrize(("effort_key", "provider_key"), _EFFORT_KEYS)
    @pytest.mark.parametrize("provider", ["openai", "ollama"])
    def test_max_is_refused_elsewhere(
        self, effort_key: str, provider_key: str, provider: str
    ) -> None:
        env = {**_BASE, "OLLAMA_BASE_URL": "http://localhost:11434"}
        with pytest.raises(ValueError, match=f"{effort_key}.*'max'.*anthropic"):
            build_settings({**env, provider_key: provider, effort_key: "max"})

    def test_the_ignored_judge_effort_never_refuses_a_save(self) -> None:
        s = build_settings({**_BASE, "SEARCH_JUDGE_REASONING_EFFORT": "max"})
        assert s.LLM_PROVIDER == "openai"
        assert s.SEARCH_JUDGE_REASONING_EFFORT == "max"

    def test_an_ignored_judge_provider_does_not_ask_for_ollama(self) -> None:
        s = build_settings({**_BASE, "SEARCH_JUDGE_PROVIDER": "ollama"})
        assert s.OLLAMA_BASE_URL is None

    def test_an_invalid_judge_provider_never_fails_building_settings(self) -> None:
        s = build_settings({**_BASE, "SEARCH_JUDGE_PROVIDER": "gemini"})

        assert s.SEARCH_JUDGE_PROVIDER == s.SEARCH_PLANNER_PROVIDER

    def test_a_stale_retired_key_never_fails_building_settings(self) -> None:
        s = build_settings(
            {
                **_BASE,
                "SEARCH_PLANNER_REASONING_EFFORT": "max",
                "SEARCH_PLANNER_PROVIDER": "gemini",
                "SEARCH_READER_PROVIDER": "gemini",
                "SEARCH_NOTES_PROVIDER": "gemini",
            }
        )
        assert s.LLM_PROVIDER == "openai"

    def test_max_follows_the_step_not_the_deployment(self) -> None:
        env = {**_ANTHROPIC, "SEARCH_ANSWER_PROVIDER": "openai"}
        with pytest.raises(ValueError, match="SEARCH_ANSWER_REASONING_EFFORT"):
            build_settings({**env, "SEARCH_ANSWER_REASONING_EFFORT": "max"})

    def test_an_unknown_effort_is_still_refused(self) -> None:
        with pytest.raises(ValueError, match="OCR_REASONING_EFFORT must be one of"):
            build_settings({**_ANTHROPIC, "OCR_REASONING_EFFORT": "turbo"})
