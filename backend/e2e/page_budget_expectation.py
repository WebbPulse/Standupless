"""Whether a run that is expected to enforce the page budget is actually recording page loads.

The shared e2e workflow resolves `page-budget.json` and exports `PERF_RESULTS_PATH` only when
it finds the file. When it does not, it skips the budget with a log line and the page-load
tests still pass, because the harness writes nothing without `PERF_RESULTS_PATH`. On the
environments listed in `BUDGET_ENVIRONMENTS` that silence is a failure: the suite stops
instead of passing without a gate.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

BUDGET_ENVIRONMENTS: Final = frozenset({"staging"})
"""The `E2E_ENVIRONMENT` values whose runs must record page loads for the budget gate."""

RESULTS_ENV_VAR: Final = "PERF_RESULTS_PATH"
"""The variable the shared workflow sets once it has found the budget file."""


def unrecorded_budget_reason(environ: Mapping[str, str], budget_file: Path | None) -> str | None:
    """Why the page loads of this run would go ungated although a budget is expected.

    Args:
        environ: The process environment.
        budget_file: The `page-budget.json` the suite found, or None when there is none.

    Returns:
        A message naming what is missing, or None when the run records for the gate or is
        on an environment that does not enforce the budget.
    """
    environment = environ.get("E2E_ENVIRONMENT", "").strip()
    if environment not in BUDGET_ENVIRONMENTS:
        return None
    if budget_file is None:
        return f"the {environment} run enforces the page budget, but no page-budget.json was found above the suite"
    if not environ.get(RESULTS_ENV_VAR, "").strip():
        return (
            f"the {environment} run enforces the page budget in {budget_file}, but {RESULTS_ENV_VAR} is unset, "
            "so the shared workflow did not find the file and skipped the gate; check the caller's "
            "page-budget-config input against its working-directory"
        )
    return None
