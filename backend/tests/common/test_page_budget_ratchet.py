"""Unit tests for the check that page-load ceilings and baselines only ratchet down without a decision."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.check_page_budget_ratchet import (
    RaisedCeiling,
    main,
    raised_ceilings,
    ratchet_failure,
)

BASE: dict[str, object] = {
    "runs": 5,
    "pages": {
        "home": {"max_ready_ms": 5000, "max_lcp_ms": 4500},
        "board": {"max_ready_ms": 2500, "max_lcp_ms": 2500},
    },
}


def _budget(**pages: dict[str, float]) -> dict[str, object]:
    """A budget document whose pages are the base pages overridden by `pages`.

    Args:
        **pages: Page entries to replace or add.

    Returns:
        The budget document.
    """
    base_pages = BASE["pages"]
    assert isinstance(base_pages, dict)
    return {"runs": 5, "pages": {**base_pages, **pages}}


def test_a_lowered_ceiling_passes_without_a_decision() -> None:
    """Lowering a ceiling is the ratchet's direction and needs no decision."""
    head = _budget(board={"max_ready_ms": 2000, "max_lcp_ms": 2500})
    assert ratchet_failure(BASE, head, "") is None


def test_a_raised_ceiling_fails_without_a_decision() -> None:
    """Raising a ceiling with no decision in the body fails and names the ceiling."""
    head = _budget(board={"max_ready_ms": 4400, "max_lcp_ms": 2500})
    failure = ratchet_failure(BASE, head, "Moves the board ceiling.")
    assert failure is not None
    assert "board.max_ready_ms rises from 2500 to 4400" in failure


def test_a_raised_ceiling_passes_with_a_decision_in_the_body() -> None:
    """A `Decision (page budget` line in the body lets the raise through."""
    head = _budget(board={"max_ready_ms": 4400, "max_lcp_ms": 2500})
    body = "**Decision (page budget, 2026-12-17):** calibrate to CI. Why: runner medians."
    assert ratchet_failure(BASE, head, body) is None


def test_new_and_removed_pages_are_not_raises() -> None:
    """A page only the head has is new, and one only the base has was removed."""
    head = {"runs": 5, "pages": {"home": {"max_ready_ms": 5000, "max_lcp_ms": 4500}, "triage": {"max_ready_ms": 9000}}}
    assert raised_ceilings(BASE, head) == []


def test_a_new_metric_on_an_existing_page_is_not_a_raise() -> None:
    """A metric the base page did not have is a new ceiling, not a raised one."""
    head = _budget(home={"max_ready_ms": 5000, "max_lcp_ms": 4500, "max_inp_ms": 9999})
    assert raised_ceilings(BASE, head) == []


def test_every_raised_metric_is_reported_in_order() -> None:
    """Each raised metric on each page is listed, pages then metrics in sorted order."""
    head = _budget(
        home={"max_ready_ms": 5100, "max_lcp_ms": 4600},
        board={"max_ready_ms": 2600, "max_lcp_ms": 2500},
    )
    assert raised_ceilings(BASE, head) == [
        RaisedCeiling("board", "max_ready_ms", 2500, 2600),
        RaisedCeiling("home", "max_lcp_ms", 4500, 4600),
        RaisedCeiling("home", "max_ready_ms", 5000, 5100),
    ]


def test_a_branch_that_adds_the_budget_file_passes() -> None:
    """With no base budget nothing can have been raised."""
    assert ratchet_failure(None, BASE, "") is None


def test_a_budget_without_pages_is_refused() -> None:
    """A document with no pages object is malformed, not silently allowed."""
    with pytest.raises(ValueError, match="no pages object"):
        raised_ceilings(BASE, {"runs": 5})


def test_main_reads_the_files_and_the_body(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The command exits 1 on an undecided raise and 0 once the body records the decision."""
    base_file = tmp_path / "base.json"
    head_file = tmp_path / "head.json"
    base_file.write_text(json.dumps(BASE))
    head_file.write_text(json.dumps(_budget(home={"max_ready_ms": 6000, "max_lcp_ms": 4500})))

    monkeypatch.setenv("PR_BODY", "No decision here.")
    assert main([str(base_file), str(head_file)]) == 1

    monkeypatch.setenv("PR_BODY", "**Decision (page budget, 2026-12-17):** raise home.")
    assert main([str(base_file), str(head_file)]) == 0


def test_main_passes_when_the_base_has_no_budget_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing base file is a new budget, so the command passes."""
    head_file = tmp_path / "head.json"
    head_file.write_text(json.dumps(BASE))
    monkeypatch.delenv("PR_BODY", raising=False)
    assert main([str(tmp_path / "absent.json"), str(head_file)]) == 0


def test_main_refuses_bad_usage() -> None:
    """Anything but two paths is a usage error."""
    assert main([]) == 2


def _with_baseline(document: dict[str, object], **pages: dict[str, float | None]) -> dict[str, object]:
    """A copy of a budget document carrying a CI runner baseline for `pages`.

    Args:
        document: The budget document to extend.
        **pages: The baseline medians by page.

    Returns:
        The budget document with its baseline.
    """
    baseline = {"run_id": 1, "runner": "ubuntu-latest", "date": "2026-12-17", "pages": pages}
    return {**document, "baseline": baseline}


def test_adding_a_baseline_is_not_a_raise() -> None:
    """A baseline the base did not record is new, not raised."""
    head = _with_baseline(BASE, home={"ready_ms": 3320, "lcp_ms": 3308, "inp_ms": None})
    assert raised_ceilings(BASE, head) == []


def test_a_raised_baseline_fails_without_a_decision() -> None:
    """Raising a baseline median needs the same decision as raising a ceiling."""
    base = _with_baseline(BASE, home={"ready_ms": 3320, "lcp_ms": 3308, "inp_ms": None})
    head = _with_baseline(BASE, home={"ready_ms": 3600, "lcp_ms": 3308, "inp_ms": None})
    failure = ratchet_failure(base, head, "")
    assert failure is not None
    assert "baseline.home.ready_ms rises from 3320 to 3600" in failure
    assert ratchet_failure(base, head, "**Decision (page budget, 2026-12-17):** rebaseline.") is None


def test_a_lowered_baseline_passes_without_a_decision() -> None:
    """A faster baseline is the ratchet's direction."""
    base = _with_baseline(BASE, home={"ready_ms": 3320, "lcp_ms": 3308})
    head = _with_baseline(BASE, home={"ready_ms": 3000, "lcp_ms": 3308})
    assert ratchet_failure(base, head, "") is None


def test_a_malformed_baseline_is_refused() -> None:
    """A baseline that is not an object is malformed, not silently allowed."""
    with pytest.raises(ValueError, match="baseline is not an object"):
        raised_ceilings(BASE, {**BASE, "baseline": []})
