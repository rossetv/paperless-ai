"""Exceptions raised by the search pipeline."""

from __future__ import annotations


class SearchError(Exception):
    """Base for search-pipeline failures.

    The HTTP API and the MCP server catch this to turn a pipeline failure into a
    structured response.
    """


class AppStateNotAttachedError(SearchError):
    """A request reached a handler before ``attach_app_state`` ran.

    Raised by :func:`search.appstate.get_app_state` instead of letting a
    confusing ``AttributeError`` surface deep in a handler.
    """


class RowVanishedError(SearchError):
    """A row confirmed to exist came back ``None`` from its own ``UPDATE``.

    The row vanished mid-transaction, a data-integrity fault. This is an
    exception rather than an ``assert`` because ``python -O`` strips asserts.
    """


class LlmBudgetExceededError(SearchError):
    """A search attempted more LLM chat calls than its per-query budget."""


class ProviderOutOfCreditError(SearchError):
    """An AI provider refused a search call because the account is out of credit.

    Raised instead of a "not found" answer, which would blame the documents for
    what is a billing problem. The message is safe to show the person.
    """

    def __init__(self) -> None:
        super().__init__(
            "The AI provider refused the request: your account is out of credit."
        )
