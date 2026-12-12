"""Query-text helpers: the trivial-query predicate."""

from __future__ import annotations

import re


# A query is "trivial" (worth skipping the planner LLM for) only when it is
# short and carries no temporal or entity signal. Any doubt runs the planner.
_TRIVIAL_QUERY_MAX_WORDS = 3

# Relative-date and temporal words that imply the planner should derive a date
# filter — their presence makes a query non-trivial.
_TEMPORAL_WORDS = frozenset(
    {
        "last",
        "since",
        "ago",
        "year",
        "years",
        "month",
        "months",
        "week",
        "weeks",
        "day",
        "days",
        "yesterday",
        "today",
        "recent",
        "past",
        "before",
        "after",
        "during",
        "between",
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    }
)

# Punctuation that signals an identifier / reference / handle the planner would
# lift into keyword_terms — its presence makes a query non-trivial.
_ENTITY_PUNCTUATION = re.compile(r"[@#/£$€%]")


def is_trivial_query(query: str) -> bool:
    """Return whether *query* is a short, signal-free keyword lookup.

    Trivial = at most ``_TRIVIAL_QUERY_MAX_WORDS`` words AND no digit, no
    temporal word, no identifier punctuation, and no proper-noun token beyond
    the first word (an interior capitalised word suggests an entity the planner
    would resolve). When trivial, the caller may skip the planner LLM call and
    build the fallback-shaped plan directly; retrieval still runs vector + FTS
    on the raw query, so nothing is lost.
    """
    words = query.split()
    if not words or len(words) > _TRIVIAL_QUERY_MAX_WORDS:
        return False
    if any(character.isdigit() for character in query):
        return False
    if _ENTITY_PUNCTUATION.search(query):
        return False
    if any(word.casefold() in _TEMPORAL_WORDS for word in words):
        return False
    for word in words[1:]:
        if word[:1].isupper():
            return False
    return True
