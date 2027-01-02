"""`SearchQuery.matches_text` turns text away on a substring check, and answers what splitting it would."""

from __future__ import annotations

import pytest

from app.common.db.dynamo.search_index import (
    _tokens,  # pyright: ignore[reportPrivateUsage]
    parse_query,
)

TEXTS: list[str] = [
    "",
    "a",
    "Zebra",
    "ZEBRA audits",
    "subzebra",
    "zebra-audit, (done)",
    "under_score zebra",
    "Café crème",
    "CAFE\u0301",
    "İstanbul ISTANBUL",
    "Straße STRASSE",
    "Kelvin \u212a9 sign",
    "日本語の検索 API",
    "проверка поиска v2",
    "بحث 42",
    "🦓 zebra🦓audit",
    "the of an",
]

QUERIES: list[str] = [
    *TEXTS,
    " ",
    "z",
    "ze",
    "zeb",
    "th",
    "é",
    "caf",
    "k9",
    "ist",
    "ss",
    "-",
    "...",
    "audit zeb",
    "v2",
    "42",
]


@pytest.mark.parametrize("query", QUERIES)
def test_text_turned_away_early_is_text_its_terms_refuse(query: str) -> None:
    """The substring check never changes an answer, whatever the case, accents, script, punctuation or length."""
    for typed in (query, query.upper(), query.lower()):
        terms = parse_query(typed)
        for title in TEXTS:
            for body in (None, *TEXTS):
                assert terms.matches_text(title, body) == terms.matches(_tokens(title, body))


def test_text_missing_a_term_is_never_split(monkeypatch: pytest.MonkeyPatch) -> None:
    """Text without the query's words, and any text for an empty query, costs no split."""
    misses = (parse_query("zebra audit"), parse_query(""))

    def refused(*parts: str | None) -> None:
        """Fail the test when the text is split."""
        raise AssertionError(parts)

    monkeypatch.setattr("app.common.db.dynamo.search_index._tokens", refused)

    assert not any(query.matches_text("Routine audit", "of chores") for query in misses)
