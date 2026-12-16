"""The answering agent's prompt and code name no kind of document or question.

Code never predicts the question: the agent works out what each one needs. So
the prompt, the loop and the tools must not name a document type, an issuer's
kind of business, or a question's wording; a word here means someone tuned the
agent to one kind of question.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import search

SEARCH_DIR = Path(search.__file__).parent
FILES = ("agent_prompt.py", "agent.py", "agent_tools.py")

# Kinds of document, of issuer and of personal record.
DOCUMENT_WORDS = (
    "invoice",
    "bill",
    "receipt",
    "payslip",
    "pay slip",
    "salary",
    "salaries",
    "wage",
    "payroll",
    "tax",
    "bank statement",
    "statement",
    "licence",
    "license",
    "passport",
    "visa",
    "insurance",
    "insurer",
    "policy number",
    "mortgage",
    "loan",
    "pension",
    "electricity",
    "gas",
    "utility",
    "utilities",
    "broadband",
    "phone",
    "rent",
    "lease",
    "vet",
    "microchip",
    "firearm",
    "driving",
    "citizenship",
    "blood test",
    "vitamin",
    "medical",
    "deposit",
    "shares",
    "membership",
    "certificate",
    "contract",
)
# Kinds of question, and the wording people ask them in.
QUESTION_WORDS = (
    "renew",
    "renewal",
    "expire",
    "expiry",
    "expiration",
    "pay rise",
    "gross pay",
    "year on year",
    "how much did",
    "how much have i",
    "how many documents",
    "when does my",
    "what is my",
    "what's my",
    "list my",
    "chart it",
)
FORBIDDEN = DOCUMENT_WORDS + QUESTION_WORDS

# "bill" as a verb: a tool says it does not spend the owner's money.
ALLOWED_PHRASES = ("not bill the archive owner",)


def _pattern(words: tuple[str, ...]) -> re.Pattern[str]:
    alternatives = "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in words)
    return re.compile(rf"\b(?:{alternatives})(?:s|es)?\b", re.IGNORECASE)


def find_forbidden(text: str) -> list[str]:
    """Every forbidden word in *text*, outside the allowed phrases."""
    for phrase in ALLOWED_PHRASES:
        text = re.sub(re.escape(phrase), " ", text, flags=re.IGNORECASE)
    return [m.group(0) for m in _pattern(FORBIDDEN).finditer(text)]


@pytest.mark.parametrize("name", FILES)
def test_the_agent_names_no_kind_of_document_or_question(name: str) -> None:
    text = (SEARCH_DIR / name).read_text(encoding="utf-8")

    assert find_forbidden(text) == []


@pytest.mark.parametrize(
    "line",
    [
        "Add every electricity bill.",
        "Read the payslips first.",
        "When does my  passport run out?",
        "Check the insurance\npolicy number.",
    ],
)
def test_a_document_or_question_word_is_caught(line: str) -> None:
    assert find_forbidden(line)


def test_a_word_that_only_contains_a_forbidden_one_passes() -> None:
    assert find_forbidden("syntax, billed, taxonomy, vetted, gasket, current") == []
