"""Issue key lists after a magic word: which keys a word governs, and in linear time."""

from __future__ import annotations

import re
from typing import Callable, Sequence

import pytest

from app.common import issue_key_search
from app.common.issue_key_search import (
    MAX_SUBJECT_LENGTH,
    commit_subject,
    extract,
    find_closing,
    find_keys,
    find_referencing,
    find_related,
    own_keys,
)
from tests.common.work_steps import CountingPattern, CountingText, Steps, count_pattern_steps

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


def _growth(steps: Steps, run: Callable[[int], object]) -> float:
    """How many times more steps the 600 characters after the first 200 cost than the 150 before them.

    Comparing what is added leaves out the fixed cost of a run. Work in step with the
    length gives about 4, and work that grows with its square about 16.
    """
    totals: list[int] = []
    for length in (50, 200, 800):
        before = steps.total
        run(length)
        totals.append(steps.total - before)
    short, middle, long = totals
    assert middle - short >= 150
    return (long - middle) / (middle - short)


@pytest.mark.parametrize(("unit", "end"), [(" ", "x"), (" ", "an"), ("\t\n ", "andx"), (" ", ",x"), (", ", "")])
def test_a_long_whitespace_run_after_a_key_is_scanned_in_linear_time(
    monkeypatch: pytest.MonkeyPatch, unit: str, end: str
) -> None:
    """Untrusted pull request text cannot make the list scan backtrack quadratically."""
    steps = count_pattern_steps(monkeypatch, issue_key_search)

    def scan(length: int) -> None:
        """Read the keys after each kind of word, with about `length` characters after each key."""
        tail = unit * (length // len(unit)) + end
        text = "Fixes ABC-1" + tail + " Refs ABC-2" + tail + " Relates to ABC-3" + tail
        assert find_closing(text, PREFIXES) == {("team-a", 1): "fixes"}
        assert find_referencing(text, PREFIXES) == {("team-a", 2): "refs"}
        assert find_related(text, PREFIXES) == {("team-a", 3): "relates to"}

    assert _growth(steps, scan) < 5


def _moving(
    *, title: str = "", body: str = "", commit_messages: Sequence[str] = (), promotion: bool = False
) -> set[str]:
    """The keys `extract` says move for these pull request sources."""
    found = extract(PREFIXES, title=title, body=body, commit_messages=commit_messages, promotion=promotion)
    return {row.key for row in found if row.moves_status}


@pytest.mark.parametrize(
    ("title", "moving"),
    [
        ("ABC-1: Allowlist a rule until XYZ-2", {"ABC-1"}),
        ("ABC-1 ABC-2: Add export", {"ABC-1", "ABC-2"}),
        ("[ABC-1, XYZ-2] Ship both", {"ABC-1", "XYZ-2"}),
        ("Fix login (ABC-1)", {"ABC-1"}),
        ("Fix login after XYZ-2 (ABC-1)", {"ABC-1"}),
        ("Fix login after XYZ-2", set()),
    ],
)
def test_only_the_keys_a_title_names_as_its_own_move(title: str, moving: set[str]) -> None:
    """A key later in a title is mentioned in passing and links without moving (STUP-1245, FLAG-112)."""
    assert _moving(title=title) == moving
    assert {row.key for row in extract(PREFIXES, title=title)} >= moving


def test_a_squash_subject_follows_the_title_rule() -> None:
    """A squash commit repeats the title, so a key mentioned later in it moves nothing at release either."""
    assert _moving(commit_messages=["ABC-1: Allowlist a rule until XYZ-2 (#103)"]) == {"ABC-1"}


def test_a_closing_word_still_moves_a_key_the_title_only_mentions() -> None:
    """`Fixes` is said on purpose, wherever the key sits."""
    assert _moving(title="ABC-1: Tidy up", body="Fixes XYZ-2") == {"ABC-1", "XYZ-2"}


def test_a_release_title_moves_every_key_it_lists() -> None:
    """A release's title lists what it ships, and a merge commit of a release repeats it."""
    assert _moving(title="Release 2026-12-16: ABC-1 home perf, XYZ-2 trust", promotion=True) == {"ABC-1", "XYZ-2"}
    assert _moving(commit_messages=["Merge pull request #88 from acme/release/2026-12-17-e24b\n\nShip ABC-1"]) == {
        "ABC-1"
    }
    assert _moving(commit_messages=["Merge pull request #12 from acme/abc-9-x\n\nShip ABC-1"]) == set()


def test_a_merge_commit_title_behind_a_long_whitespace_run_is_read_in_linear_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A merge commit whose title opens with a long run of spaces cannot stall the push consumer (STUP-1258)."""
    monkeypatch.setattr(issue_key_search, "MAX_SUBJECT_LENGTH", 1_000_000)
    steps = count_pattern_steps(monkeypatch, issue_key_search)

    def read(length: int) -> None:
        """Read a merge commit whose title follows `length` spaces."""
        message = "Merge pull request #1 from o/b\n\n" + " " * length + "x"
        assert extract(PREFIXES, commit_messages=[message]) == []

    assert _growth(steps, read) < 5


@pytest.mark.parametrize(
    "title",
    ["  ABC-1: Fix it", "\t\n ABC-1: Fix it", "  [ABC-1] Fix it", "  [  ABC-1  ] Fix it", " ( ABC-1 ) Fix it"],
)
def test_leading_whitespace_does_not_hide_the_keys_a_title_opens_with(title: str) -> None:
    """A key still opens the line when whitespace comes before it or inside its bracket."""
    assert _moving(title=title) == {"ABC-1"}
    assert _moving(commit_messages=[f"Merge pull request #1 from o/b\n\n{title.strip()}"]) == {"ABC-1"}
    assert _moving(commit_messages=[f"Merge pull request #1 from o/b\n\n  {title.strip()}"]) == {"ABC-1"}


@pytest.mark.parametrize(
    ("head", "unit", "tail"),
    [
        ("", " ", "x"),
        ("[", " ", "x"),
        ("(", "\t ", "x"),
        ("", "( ", "x"),
        ("", "[ ", "x"),
        ("", "([ ", "x"),
        ("[ABC-1", " ", "x"),
        ("[ABC-1]", " ", "x"),
        ("Fix it (ABC-1) (#1)", " ", "x"),
        ("[", "ABC-1 ", "!"),
        ("", "(ABC-1 ", "!"),
        ("ABC-1", " ,", "x"),
        ("ABC-1", " and", "x"),
    ],
)
def test_parsing_work_grows_linearly_with_a_near_miss_subject(
    monkeypatch: pytest.MonkeyPatch, head: str, unit: str, tail: str
) -> None:
    """With the length cap lifted, four times the text costs about four times the steps, not sixteen."""
    monkeypatch.setattr(issue_key_search, "MAX_SUBJECT_LENGTH", 1_000_000)
    steps = count_pattern_steps(monkeypatch, issue_key_search)

    def parse(length: int) -> None:
        """Parse a subject of about `length` characters as a title and as a merge commit's."""
        title = CountingText(head + unit * (length // len(unit)) + tail, steps)
        own_keys(title)
        extract(PREFIXES, title=title, commit_messages=[f"Merge pull request #1 from o/b\n\n{title}"])

    assert _growth(steps, parse) < 5


def test_blank_lines_before_a_merge_commit_title_are_skipped_in_linear_time() -> None:
    """The title is the next non-empty line however many blank ones come first."""
    steps = Steps()

    def split(blank: int) -> None:
        """Split a merge commit with `blank` empty lines before its title."""
        message = CountingText("Merge pull request #1 from o/b" + "\n" * blank + "ABC-1: Fix it\nBody", steps)
        assert commit_subject(message) == ("Merge pull request #1 from o/b\nABC-1: Fix it", "Body")

    assert _growth(steps, split) < 5


@pytest.mark.parametrize(
    "slow",
    [r"^\s*[\[(]?\s*[A-Z]+-\d+", r"\s*(?:,\s*)?\s*and"],
    ids=["leading keys before STUP-1258", "whitespace on both sides of an optional comma"],
)
def test_the_step_count_shows_a_pattern_that_backtracks_quadratically(slow: str) -> None:
    """The growth limit would catch a pattern that can split one run of spaces in every possible way."""
    steps = Steps()
    pattern = CountingPattern(re.compile(slow), steps)

    assert _growth(steps, lambda length: pattern.match(" " * length + "x")) > 12


def test_only_the_ends_of_an_overlong_subject_are_read_for_its_own_keys() -> None:
    """Keys past the cap are not read, while the runs that open and end the line still are."""
    filler = "x" * MAX_SUBJECT_LENGTH

    assert own_keys(f"ABC-1: {filler} (ABC-2)") == "ABC-1 (ABC-2)"
    assert own_keys(f"[{' ' * MAX_SUBJECT_LENGTH}ABC-1] {filler}") == ""


def test_a_key_the_length_cap_cuts_through_is_not_read_as_a_shorter_one() -> None:
    """Cutting `ABC-123` to `ABC-12` would move an issue the subject never named."""
    opening = "ABC-1" + " " * (MAX_SUBJECT_LENGTH - len("ABC-1") - len("ABC-12"))

    assert own_keys(f"{opening}ABC-123 then more") == opening


@pytest.mark.parametrize("digits", ["1" * 10, "1" * 39, "1" * 4301, "0", "012", "0" * 10 + "1"])
def test_a_number_no_issue_could_have_is_not_a_key(digits: str) -> None:
    """An oversized or zero-led number names nothing from any source, not even a shorter key."""
    key = f"ABC-{digits}"

    assert find_keys(key, PREFIXES) == []
    assert find_closing(f"Fixes {key}", PREFIXES) == {}
    assert own_keys(f"{key}: Fix it ({key})") == ""
    assert extract(PREFIXES, branch=f"tw/{key}-x", title=f"{key}: Fix it", body=f"Fixes {key}") == []
    assert extract(PREFIXES, commit_messages=[f"{key}: Fix it"]) == []


def test_a_real_key_beside_an_oversized_one_is_still_read() -> None:
    """The oversized number is dropped alone, and nine digits still make a key."""
    found = extract(PREFIXES, commit_messages=["ABC-" + "1" * 39 + ": Fix it", "ABC-2: Fix it", "XYZ-999999999: Go"])

    assert [(row.key, row.number, row.moves_status) for row in found] == [
        ("ABC-2", 2, True),
        ("XYZ-999999999", 999999999, True),
    ]


def _drop_first_lines(text: CountingText) -> None:
    """Skip blank lines by taking each one off the front of the list."""
    lines = text.splitlines()
    while lines and not lines[0]:
        lines.pop(0)


def _delete_first_lines(text: CountingText) -> None:
    """Skip blank lines by deleting each one from the front of the list."""
    lines = text.splitlines()
    while lines and not lines[0]:
        del lines[0]


def _copy_lines(text: CountingText) -> None:
    """Skip blank lines by copying the rest once for each."""
    lines = text.splitlines()
    while lines and not lines[0]:
        lines = lines[1:]


def _copy_text(text: CountingText) -> None:
    """Skip leading whitespace by copying the rest once for each character."""
    while text[:1].isspace():
        text = text[1:]


@pytest.mark.parametrize("skip", [_drop_first_lines, _delete_first_lines, _copy_lines, _copy_text])
def test_the_step_count_shows_text_that_is_shifted_or_copied_quadratically(
    skip: Callable[[CountingText], None],
) -> None:
    """The growth limit would catch a loop that moves the rest of the text once for each thing it skips."""
    steps = Steps()

    assert _growth(steps, lambda length: skip(CountingText("\n" * length + "x", steps))) > 12
