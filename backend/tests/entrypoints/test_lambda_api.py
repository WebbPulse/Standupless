"""The single API function serves exactly what the per-domain functions serve between them.

The zip module's API function replaces the per-domain image functions, so a route one of
them answers and the API function does not would break at cutover. `run.sh` is what the
Web Adapter execs, so its mode and the module it runs are pinned here too.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import pytest

from app import lambda_api
from app.common.composition.domains import DOMAIN_NAMES, DOMAINS
from app.common.composition.wiring import build_domain_app

RUN_SH = Path(__file__).resolve().parents[2] / "run.sh"


def _paths(app: Any) -> set[str]:
    """Every declared path of an application, with any lazily built domain built first."""
    loader = getattr(app.state, "domain_loader", None)
    if loader is not None:
        loader.load_all()
    return {path for route in app.routes if (path := getattr(route, "path", None))}


def test_the_api_app_is_the_union_of_the_domain_apps() -> None:
    """Every route a per-domain function answers, the API function answers too."""
    union: set[str] = set()
    for name in DOMAIN_NAMES:
        union |= _paths(build_domain_app(DOMAINS[name]))
    assert _paths(lambda_api.build_app()) == union


def test_the_api_app_logs_and_traces_as_the_api_service() -> None:
    """Its logs and spans are attributed to the API function, not to any one domain."""
    assert lambda_api.API.service_name == "standupless-api"


def test_main_serves_the_api_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """`main` hands uvicorn the whole application."""
    import webbpulse.lambda_entry

    served: list[Any] = []
    monkeypatch.setattr(webbpulse.lambda_entry, "run_uvicorn", served.append)

    lambda_api.main()

    assert len(served) == 1
    assert _paths(served[0]) == _paths(lambda_api.build_app())


def test_run_sh_is_executable_and_runs_the_api_entrypoint() -> None:
    """The Web Adapter execs `run.sh`, so it must be mode 0755 and start this module."""
    mode = stat.S_IMODE(os.stat(RUN_SH).st_mode)
    assert mode == 0o755
    script = RUN_SH.read_text()
    assert script.startswith("#!/bin/sh\n")
    assert "exec python3 -m app.lambda_api" in script
    assert "AWS_LWA_PORT" in script
