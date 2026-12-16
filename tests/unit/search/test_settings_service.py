"""Tests for search.settings_service: read, diff and re-index-impact logic."""

from __future__ import annotations

import pytest
import structlog.testing

from search.settings_service import (
    SettingView,
    reindex_required,
    validate_change_set,
    view_settings,
)


def test_view_reports_a_database_value_as_database_sourced() -> None:
    views = view_settings(config_table={"OCR_DPI": "175"}, environ={"OCR_DPI": "150"})
    by_key = {v.key: v for v in views}
    assert by_key["OCR_DPI"].effective_value == "175"
    assert by_key["OCR_DPI"].source == "database"


def test_view_reports_an_environment_value_when_not_in_the_table() -> None:
    views = view_settings(config_table={}, environ={"OCR_DPI": "150"})
    by_key = {v.key: v for v in views}
    assert by_key["OCR_DPI"].effective_value == "150"
    assert by_key["OCR_DPI"].source == "environment"


def test_view_reports_a_default_when_neither_set() -> None:
    views = view_settings(config_table={}, environ={})
    by_key = {v.key: v for v in views}
    # OCR_DPI is not set anywhere — it falls to the coded default.
    assert by_key["OCR_DPI"].source == "default"


def test_view_carries_coded_default_for_default_sourced_keys() -> None:
    """A key on its coded default gets a non-None default_value string."""
    views = view_settings(config_table={}, environ={})
    by_key = {v.key: v for v in views}
    assert by_key["OCR_DPI"].default_value == "300"
    assert by_key["CHUNK_SIZE"].default_value == "2000"
    assert by_key["EMBEDDING_MODEL"].default_value == "text-embedding-3-small"


def test_view_carries_none_default_value_for_secret_keys() -> None:
    """Secret keys never expose a coded default — default_value is None."""
    views = view_settings(config_table={}, environ={})
    by_key = {v.key: v for v in views}
    assert by_key["OPENAI_API_KEY"].default_value is None
    assert by_key["PAPERLESS_TOKEN"].default_value is None


def test_view_flags_secret_keys() -> None:
    views = view_settings(config_table={}, environ={})
    by_key = {v.key: v for v in views}
    assert by_key["OPENAI_API_KEY"].is_secret is True
    assert by_key["PAPERLESS_TOKEN"].is_secret is True
    assert by_key["OCR_DPI"].is_secret is False


def test_view_covers_every_config_key_but_the_hidden_ones() -> None:
    """view_settings returns one SettingView per offered config key, no more."""
    from common.config import CONFIG_KEYS, HIDDEN_KEYS

    views = view_settings(config_table={}, environ={})
    assert {v.key for v in views} == set(CONFIG_KEYS) - set(HIDDEN_KEYS)
    assert all(isinstance(v, SettingView) for v in views)


def test_the_judge_and_the_internal_scan_are_not_offered_but_still_saved() -> None:
    keys = {v.key for v in view_settings(config_table={}, environ={})}
    hidden = {"SEARCH_JUDGE_MODEL", "SEARCH_GATE_JUDGE", "SEARCH_LOOKUP_SCAN"}
    assert not hidden & keys
    changed = validate_change_set(
        changes={
            "SEARCH_JUDGE_MODEL": "gpt-6-luna",
            "SEARCH_GATE_JUDGE": "false",
            "SEARCH_LOOKUP_SCAN": "on",
        },
        config_table={},
        environ=_SECRETS,
    )
    assert changed == hidden


@pytest.mark.parametrize(
    "key, value",
    [
        ("SEARCH_LOOKUP_CANDIDATES", "9"),
        ("SEARCH_LOOKUP_CANDIDATES", "201"),
        ("SEARCH_LOOKUP_READ_TOKENS", "7999"),
        ("SEARCH_LOOKUP_READ_TOKENS", "100001"),
        ("SEARCH_LOOKUP_READ_TOKENS", "200001"),
    ],
)
def test_validate_refuses_a_lookup_size_outside_its_range(key, value) -> None:
    with pytest.raises(ValueError, match=f"{key} must be from"):
        validate_change_set(changes={key: value}, config_table={}, environ=_SECRETS)


def test_the_retired_planner_reader_and_notes_keys_are_not_listed() -> None:
    views = view_settings(config_table={}, environ=_SECRETS)
    listed = {v.key for v in views}
    retired = {
        f"SEARCH_{step}_{kind}"
        for step in ("PLANNER", "READER", "NOTES")
        for kind in ("PROVIDER", "MODEL")
    }
    assert not retired & listed
    assert "SEARCH_ANSWER_MODEL" in listed


def test_the_retired_keys_are_still_accepted_in_a_save() -> None:
    changed = validate_change_set(
        changes={"SEARCH_NOTES_PROVIDER": "ollama", "SEARCH_READER_MODEL": "x"},
        config_table={},
        environ=_SECRETS,
    )
    assert changed == {"SEARCH_NOTES_PROVIDER", "SEARCH_READER_MODEL"}


def test_the_agent_limits_default_and_are_listed() -> None:
    views = {v.key: v for v in view_settings(config_table={}, environ=_SECRETS)}
    assert views["SEARCH_AGENT_MAX_STEPS"].default_value == "30"
    assert views["SEARCH_AGENT_MAX_TOOL_CHARS"].default_value == "600000"
    assert views["SEARCH_AGENT_MAX_SECONDS"].default_value == "240"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("SEARCH_AGENT_MAX_STEPS", "4"),
        ("SEARCH_AGENT_MAX_STEPS", "101"),
        ("SEARCH_AGENT_MAX_TOOL_CHARS", "49999"),
        ("SEARCH_AGENT_MAX_TOOL_CHARS", "3000001"),
        ("SEARCH_AGENT_MAX_SECONDS", "29"),
        ("SEARCH_AGENT_MAX_SECONDS", "901"),
    ],
)
def test_an_agent_limit_outside_its_range_is_refused(key: str, value: str) -> None:
    with pytest.raises(ValueError, match=key):
        validate_change_set(changes={key: value}, config_table={}, environ=_SECRETS)


def test_an_agent_limit_at_its_bounds_is_accepted() -> None:
    changed = validate_change_set(
        changes={
            "SEARCH_AGENT_MAX_STEPS": "5",
            "SEARCH_AGENT_MAX_TOOL_CHARS": "3000000",
            "SEARCH_AGENT_MAX_SECONDS": "900",
        },
        config_table={},
        environ=_SECRETS,
    )
    assert len(changed) == 3


def test_validate_rejects_an_unknown_key() -> None:
    with pytest.raises(ValueError, match="unknown configuration key"):
        validate_change_set(
            changes={"NOT_A_REAL_KEY": "x"},
            config_table={},
            environ={
                "PAPERLESS_TOKEN": "t",
                "OPENAI_API_KEY": "k",
            },
        )


def test_validate_rejects_a_value_that_breaks_settings() -> None:
    """A change that makes Settings invalid is rejected before it is written."""
    with pytest.raises(ValueError, match="CHUNK_SIZE"):
        validate_change_set(
            changes={"CHUNK_SIZE": "not-an-int"},
            config_table={},
            environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
        )


def test_validate_accepts_a_good_change_set() -> None:
    """A valid change set passes and returns the keys that actually changed."""
    changed = validate_change_set(
        changes={"OCR_DPI": "200", "CHUNK_SIZE": "3000"},
        config_table={"OCR_DPI": "200"},  # OCR_DPI is unchanged
        environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
    )
    # OCR_DPI was already 200 in the table — only CHUNK_SIZE changed.
    assert changed == {"CHUNK_SIZE"}


def test_validate_rejects_selecting_ollama_without_a_base_url() -> None:
    """A step may not select Ollama unless OLLAMA_BASE_URL is configured — the
    backstop for the UI's disabled Ollama option."""
    with pytest.raises(
        ValueError,
        match="Ollama address in Settings › AI before using Ollama for: Reading scans\\.",
    ):
        validate_change_set(
            changes={"OCR_PROVIDER": "ollama"},
            config_table={},
            environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
        )


def test_validate_names_the_offending_step_in_the_ollama_message() -> None:
    with pytest.raises(ValueError, match="using Ollama for: Answering agent"):
        validate_change_set(
            changes={"SEARCH_ANSWER_PROVIDER": "ollama"},
            config_table={},
            environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
        )


def test_validate_accepts_ollama_when_base_url_is_configured() -> None:
    changed = validate_change_set(
        changes={"OCR_PROVIDER": "ollama"},
        config_table={"OLLAMA_BASE_URL": "http://gpu.lan:11434/v1/"},
        environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
    )
    assert "OCR_PROVIDER" in changed


def test_validate_rejects_a_plaintext_public_paperless_url() -> None:
    with pytest.raises(ValueError, match="PAPERLESS_URL uses plaintext"):
        validate_change_set(
            changes={"PAPERLESS_URL": "http://paperless.example.com"},
            config_table={},
            environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
        )


def test_validate_rejects_a_plaintext_public_ollama_url_even_while_unused() -> None:
    """build_settings ignores OLLAMA_BASE_URL while no step uses Ollama, so
    the save is checked directly; otherwise selecting Ollama later would fail."""
    with pytest.raises(ValueError, match="OLLAMA_BASE_URL uses plaintext"):
        validate_change_set(
            changes={"OLLAMA_BASE_URL": "http://gpu.example.com:11434/v1/"},
            config_table={},
            environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
        )


def test_validate_accepts_a_plaintext_public_url_with_the_override() -> None:
    changed = validate_change_set(
        changes={
            "ALLOW_INSECURE_HTTP": "true",
            "PAPERLESS_URL": "http://paperless.example.com",
            "OLLAMA_BASE_URL": "http://gpu.example.com:11434/v1/",
        },
        config_table={},
        environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
    )
    assert "PAPERLESS_URL" in changed
    assert "OLLAMA_BASE_URL" in changed


def test_validate_rejects_selecting_openai_without_an_api_key() -> None:
    """The mirror guard fires when a step is actively switched TO OpenAI with no
    key configured anywhere."""
    with pytest.raises(
        ValueError,
        match="OpenAI API key in Settings › AI before using OpenAI for: Reading scans\\.",
    ):
        validate_change_set(
            changes={"OCR_PROVIDER": "openai"},
            config_table={},
            environ={"PAPERLESS_TOKEN": "t"},  # no OPENAI_API_KEY in the sources
        )


def test_validate_does_not_require_openai_key_for_an_unrelated_change() -> None:
    """An ordinary change must not force re-supplying the masked OPENAI_API_KEY
    secret (the secret-sentinel workflow)."""
    changed = validate_change_set(
        changes={"OCR_DPI": "175"},
        config_table={},
        environ={"PAPERLESS_TOKEN": "t"},  # no OPENAI_API_KEY in the sources
    )
    assert changed == {"OCR_DPI"}


_SECRETS = {"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"}


def test_reindex_required_is_true_when_a_reindex_key_changed() -> None:
    # CHUNK_SIZE is a re-index key; changing it stales every chunk.
    assert (
        reindex_required(
            changes={"CHUNK_SIZE": "3000", "OCR_DPI": "200"},
            config_table={},
            environ=_SECRETS,
        )
        is True
    )


def test_reindex_required_is_false_when_no_reindex_key_changed() -> None:
    # OCR_DPI and LOG_LEVEL hot-load with no re-index.
    assert (
        reindex_required(
            changes={"OCR_DPI": "200", "LOG_LEVEL": "DEBUG"},
            config_table={},
            environ=_SECRETS,
        )
        is False
    )


def test_reindex_required_of_an_empty_change_set_is_false() -> None:
    assert reindex_required(changes={}, config_table={}, environ=_SECRETS) is False


def test_reindex_required_is_false_for_a_bare_chat_provider_flip() -> None:
    """The embedding provider is decoupled from the chat provider, so flipping
    only LLM_PROVIDER does not move embeddings and needs no re-index."""
    assert (
        reindex_required(
            changes={"LLM_PROVIDER": "ollama"},
            config_table={},
            environ=_SECRETS,
        )
        is False
    )


def test_reindex_required_is_true_when_embedding_provider_changes() -> None:
    """Changing the embedding provider stales every stored vector."""
    assert (
        reindex_required(
            changes={"EMBEDDING_PROVIDER": "ollama"},
            config_table={},
            environ=_SECRETS,
        )
        is True
    )


def test_validate_rejects_ollama_provider_with_an_openai_embedding_model() -> None:
    """Switching the embedding provider to Ollama while the model is an OpenAI
    one is refused — saving it would wipe the index and then fail to re-embed."""
    with pytest.raises(ValueError, match="an OpenAI model, on Ollama"):
        validate_change_set(
            changes={"EMBEDDING_PROVIDER": "ollama"},
            config_table={},
            environ=_SECRETS,
        )


def test_validate_rejects_setting_an_openai_model_while_on_ollama() -> None:
    """The guard fires on the resulting config, not just on a provider flip."""
    with pytest.raises(ValueError, match="an OpenAI model, on Ollama"):
        validate_change_set(
            changes={"EMBEDDING_MODEL": "text-embedding-3-large"},
            config_table={
                "EMBEDDING_PROVIDER": "ollama",
                "EMBEDDING_MODEL": "nomic-embed-text",
                "EMBEDDING_DIMENSIONS": "768",
            },
            environ=_SECRETS,
        )


def test_validate_accepts_ollama_embeddings_with_a_local_model() -> None:
    """Switching embeddings to Ollama WITH a local model, its dimensions, and the
    Ollama connection configured is a coherent, allowed change."""
    changed = validate_change_set(
        changes={
            "EMBEDDING_PROVIDER": "ollama",
            "EMBEDDING_MODEL": "nomic-embed-text",
            "EMBEDDING_DIMENSIONS": "768",
        },
        # Ollama must have an address before a step may use it.
        config_table={"OLLAMA_BASE_URL": "http://gpu.lan:11434/v1/"},
        environ=_SECRETS,
    )
    assert changed == {"EMBEDDING_PROVIDER", "EMBEDDING_MODEL", "EMBEDDING_DIMENSIONS"}


@pytest.mark.parametrize("blank", ["", "   "])
def test_view_treats_a_blank_environment_value_as_the_default(blank: str) -> None:
    view = {
        v.key: v for v in view_settings(config_table={}, environ={"LOG_LEVEL": blank})
    }

    assert view["LOG_LEVEL"].effective_value is None
    assert view["LOG_LEVEL"].source == "default"


def test_view_keeps_a_blank_environment_value_where_blank_is_a_value() -> None:
    view = {
        v.key: v
        for v in view_settings(config_table={}, environ={"OCR_REFUSAL_MARKERS": ""})
    }

    assert view["OCR_REFUSAL_MARKERS"].effective_value == ""
    assert view["OCR_REFUSAL_MARKERS"].source == "environment"


def test_validate_refuses_anthropic_without_a_key_and_names_the_steps() -> None:
    with pytest.raises(ValueError, match="Anthropic API key in Settings › AI") as exc:
        validate_change_set(
            changes={
                "OCR_PROVIDER": "anthropic",
                "SEARCH_ANSWER_PROVIDER": "anthropic",
            },
            config_table={},
            environ=_SECRETS,
        )
    assert str(exc.value).endswith(
        "before using Anthropic for: Reading scans, Answering agent."
    )


def test_a_judge_pinned_to_anthropic_does_not_block_leaving_anthropic() -> None:
    """The judge is hidden, so it must not hold the Anthropic key in place."""
    every_step = (
        "OCR_PROVIDER",
        "CLASSIFY_PROVIDER",
        "SEARCH_PLANNER_PROVIDER",
        "SEARCH_ANSWER_PROVIDER",
        "SEARCH_READER_PROVIDER",
        "SEARCH_NOTES_PROVIDER",
    )
    saved = {key: "anthropic" for key in every_step}
    saved.update(SEARCH_JUDGE_PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant-x")
    changes = {key: "openai" for key in every_step}
    changes["ANTHROPIC_API_KEY"] = ""

    changed = validate_change_set(changes=changes, config_table=saved, environ=_SECRETS)

    assert "ANTHROPIC_API_KEY" in changed


def test_validate_accepts_anthropic_with_a_key_in_the_same_save() -> None:
    changed = validate_change_set(
        changes={"OCR_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "sk-ant-x"},
        config_table={},
        environ=_SECRETS,
    )
    assert changed == {"OCR_PROVIDER", "ANTHROPIC_API_KEY"}


def test_validate_accepts_anthropic_with_a_saved_key() -> None:
    changed = validate_change_set(
        changes={"CLASSIFY_PROVIDER": "anthropic"},
        config_table={"ANTHROPIC_API_KEY": "sk-ant-x"},
        environ=_SECRETS,
    )
    assert changed == {"CLASSIFY_PROVIDER"}


def test_validate_refuses_dropping_the_key_while_a_step_uses_anthropic() -> None:
    with pytest.raises(ValueError, match=r"Anthropic for: Reading scans\."):
        validate_change_set(
            changes={"ANTHROPIC_API_KEY": ""},
            config_table={"OCR_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"},
            environ=_SECRETS,
        )


def test_validate_refuses_anthropic_embeddings() -> None:
    with pytest.raises(ValueError, match="EMBEDDING_PROVIDER"):
        validate_change_set(
            changes={
                "EMBEDDING_PROVIDER": "anthropic",
                "ANTHROPIC_API_KEY": "sk-ant-x",
            },
            config_table={},
            environ=_SECRETS,
        )


def test_validate_refuses_max_effort_on_a_step_that_is_not_anthropic() -> None:
    with pytest.raises(ValueError, match="'max' is valid only when its provider"):
        validate_change_set(
            changes={"SEARCH_ANSWER_REASONING_EFFORT": "max"},
            config_table={},
            environ=_SECRETS,
        )


def test_validate_accepts_max_effort_on_an_anthropic_step() -> None:
    changed = validate_change_set(
        changes={
            "SEARCH_ANSWER_PROVIDER": "anthropic",
            "ANTHROPIC_API_KEY": "sk-ant-x",
            "SEARCH_ANSWER_REASONING_EFFORT": "max",
        },
        config_table={},
        environ=_SECRETS,
    )
    assert "SEARCH_ANSWER_REASONING_EFFORT" in changed


def test_view_reports_step_defaults_as_the_server_resolves_them() -> None:
    views = view_settings(
        config_table={
            "SEARCH_PLANNER_PROVIDER": "anthropic",
            "ANTHROPIC_API_KEY": "sk-ant-x",
        },
        environ={
            **_SECRETS,
            "LLM_PROVIDER": "ollama",
            "OLLAMA_BASE_URL": "http://localhost:11434",
        },
    )
    default = {v.key: v.default_value for v in views}
    for key in ("OCR_PROVIDER", "CLASSIFY_PROVIDER", "SEARCH_ANSWER_PROVIDER"):
        assert default[key] == "ollama"
    assert default["OCR_MODELS"] == "gemma3:27b, gemma3:12b"
    assert default["SEARCH_ANSWER_MODEL"] == "gemma3:27b"


def test_validate_refuses_clearing_the_key_with_the_connections_message() -> None:
    with pytest.raises(ValueError, match="Anthropic API key in Settings › AI"):
        validate_change_set(
            changes={"ANTHROPIC_API_KEY": ""},
            config_table={"OCR_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k"},
            environ=_SECRETS,
        )


def test_validate_refuses_a_blank_key_even_with_one_in_the_environment() -> None:
    with pytest.raises(ValueError, match="Anthropic API key in Settings › AI"):
        validate_change_set(
            changes={"ANTHROPIC_API_KEY": "  "},
            config_table={"OCR_PROVIDER": "anthropic"},
            environ={**_SECRETS, "ANTHROPIC_API_KEY": "env-key"},
        )


def test_view_does_not_repeat_the_legacy_effort_warning_for_its_default_builds() -> (
    None
):
    with structlog.testing.capture_logs() as logs:
        views = view_settings(
            config_table={"CLASSIFY_REASONING_EFFORT": "minimal"}, environ={}
        )
    assert not [
        e for e in logs if e["event"] == "config.reasoning_effort_minimal_coerced"
    ]
    by_key = {v.key: v for v in views}
    assert by_key["CLASSIFY_REASONING_EFFORT"].effective_value == "minimal"


def test_validate_treats_blank_env_secrets_as_unset() -> None:
    """Compose passes unset secrets as empty strings; they must not fail the build."""
    changed = validate_change_set(
        changes={"CHUNK_SIZE": "3000"},
        config_table={},
        environ={
            "PAPERLESS_TOKEN": "",
            "OPENAI_API_KEY": "  ",
            "ANTHROPIC_API_KEY": "",
        },
    )
    assert changed == {"CHUNK_SIZE"}


@pytest.mark.parametrize(
    ("key", "value"), [("SEARCH_TOP_K", "9999"), ("CHUNK_SIZE", "6001")]
)
def test_validate_refuses_a_number_past_its_range(key: str, value: str) -> None:
    """A save past a setting's sane range is refused, naming the range."""
    with pytest.raises(ValueError, match=rf"{key} must be from \d+ to \d+"):
        validate_change_set(
            changes={key: value},
            config_table={},
            environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
        )


def test_validate_keeps_an_unchanged_stored_number_past_its_range() -> None:
    """A value stored before the range existed still saves alongside other edits."""
    changed = validate_change_set(
        changes={"SEARCH_TOP_K": "9999", "OCR_DPI": "200"},
        config_table={"SEARCH_TOP_K": "9999"},
        environ={"PAPERLESS_TOKEN": "t", "OPENAI_API_KEY": "k"},
    )
    assert changed == {"OCR_DPI"}
