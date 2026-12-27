"""Issue key lists after a magic word: which keys a word governs, and in linear time."""

from __future__ import annotations

import time

import pytest

from app.common.issue_key_search import extract, find_closing, find_referencing, find_related

PREFIXES = {"team-a": "ABC", "team-b": ("XYZ", "OLD")}


@pytest.mark.parametrize(
    ("text", "closed"),
    [
        ("Fixes ABC-1", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1, ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1,ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1 , ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1 and ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1\nand\tABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1, and ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1,and ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1 & ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1&ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1, & ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1,&ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        (
            "Closes ABC-1, ABC-2 and XYZ-3 & OLD-4",
            {("team-a", 1): "closes", ("team-a", 2): "closes", ("team-b", 3): "closes", ("team-b", 4): "closes"},
        ),
        ("Fixes ABC-1 and ABC-2", {("team-a", 1): "fixes", ("team-a", 2): "fixes"}),
        ("Fixes ABC-1and ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1 andABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1 AND ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1 or ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1. ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1; ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1, refs ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1, , ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1 and and ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1 && ABC-2", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1,", {("team-a", 1): "fixes"}),
        ("Fixes ABC-1 and", {("team-a", 1): "fixes"}),
        ("ABC-1 is not fixed", {}),
    ],
)
def test_a_closing_word_governs_every_key_its_list_joins(text: str, closed: dict[tuple[str, int], str]) -> None:
    """Commas, `and` and `&` carry the word on; anything else ends the list."""
    assert find_closing(text, PREFIXES) == closed


def test_reference_and_related_words_share_the_same_list_rule() -> None:
    """A non-closing or related word governs a joined list just as a closing word does."""
    assert find_referencing("Refs ABC-1, ABC-2 & ABC-3", PREFIXES) == {
        ("team-a", 1): "refs",
        ("team-a", 2): "refs",
        ("team-a", 3): "refs",
    }
    assert find_related("Relates to ABC-4 and ABC-5. ABC-6", PREFIXES) == {
        ("team-a", 4): "relates to",
        ("team-a", 5): "relates to",
    }


def test_extract_holds_every_key_a_refs_list_names() -> None:
    """Through `extract`, each key in a `Refs` list holds on merge and a `Fixes` list closes."""
    found = {row.key: row for row in extract(PREFIXES, body="Fixes ABC-1 and ABC-2\nRefs ABC-3, ABC-4")}

    assert {key: row.magic_word for key, row in found.items()} == {
        "ABC-1": "fixes",
        "ABC-2": "fixes",
        "ABC-3": None,
        "ABC-4": None,
    }
    assert {key for key, row in found.items() if row.holds_on_merge} == {"ABC-3", "ABC-4"}


@pytest.mark.parametrize(
    "tail",
    [" " * 50_000 + "x", " " * 50_000 + "an", "\t\n " * 17_000 + "andx", " " * 50_000 + ",x", ", " * 25_000],
)
def test_a_long_whitespace_run_after_a_key_is_scanned_in_linear_time(tail: str) -> None:
    """Untrusted pull request text cannot make the list scan backtrack quadratically."""
    text = "Fixes ABC-1" + tail + " Refs ABC-2" + tail + " Relates to ABC-3" + tail

    started = time.perf_counter()
    closed = find_closing(text, PREFIXES)
    referenced = find_referencing(text, PREFIXES)
    related = find_related(text, PREFIXES)
    elapsed = time.perf_counter() - started

    assert closed == {("team-a", 1): "fixes"}
    assert referenced == {("team-a", 2): "refs"}
    assert related == {("team-a", 3): "relates to"}
    assert elapsed < 0.5
