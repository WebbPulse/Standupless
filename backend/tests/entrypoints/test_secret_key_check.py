"""Startup reports whether `SECRET_KEY` is a published literal and long enough, and nothing else about it."""

from __future__ import annotations

import json
import logging
import re
import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from webbpulse.logging import JsonFormatter

from app import lambda_api
from app.common.composition.wiring import build_domain_app
from app.common.core.config import settings
from app.common.core.secret_key_check import (
    COULD_NOT_CHECK,
    KNOWN_SECRET_KEY_LITERALS,
    MINIMUM_KEY_BYTES,
    STARTUP_CHECK_EVENT,
    UnsafeSecretKeyError,
)

REPOSITORY = Path(__file__).resolve().parents[3]

PUBLISHED_KEY = re.compile(
    r"""["']SECRET_KEY["']\s*(?::|,)\s*(?:os\.environ\.get\(\s*["']SECRET_KEY["'],\s*)?["']([^"']+)["']"""
)

FRAGMENT_LENGTH = 6

ANSWERS = ("known_literal", "meets_minimum_length")


def _check_events(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """The secret key check records captured so far."""
    return [record for record in caplog.records if getattr(record, "event", None) == STARTUP_CHECK_EVENT]


def _assert_nothing_derived(record: logging.LogRecord, key: str) -> None:
    """Hold the record to its fixed fields, with no fragment of the key in the rendered line."""
    line = JsonFormatter().format(record)
    payload = json.loads(line)
    standard = {"timestamp", "level", "message", "logger", "trace_id", "span_id", "request_id", "user_id"}
    assert set(payload) - standard == {"event", *ANSWERS}
    assert payload["message"] == "secret key checked against known literals and the minimum length"
    assert all(payload[answer] in (True, False, COULD_NOT_CHECK) for answer in ANSWERS)
    assert record.exc_info is None
    fragments = {key[start : start + FRAGMENT_LENGTH] for start in range(len(key) - FRAGMENT_LENGTH + 1)}
    published = " ".join((STARTUP_CHECK_EVENT, payload["message"], *ANSWERS))
    published_words = {fragment for fragment in fragments if fragment in published}
    assert not [fragment for fragment in fragments - published_words if fragment in line]


@pytest.mark.parametrize("position", range(len(KNOWN_SECRET_KEY_LITERALS)))
def test_starting_the_api_with_a_published_key_reports_true_once(
    position: int, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Each published literal is reported by one event, and the API still starts and answers."""
    key = KNOWN_SECRET_KEY_LITERALS[position]
    monkeypatch.setenv("SECRET_KEY", key)

    with caplog.at_level(logging.INFO), TestClient(lambda_api.build_app()) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/health").status_code == 200

    (record,) = _check_events(caplog)
    assert record.__dict__["known_literal"] is True
    _assert_nothing_derived(record, key)


@pytest.mark.parametrize("suffix", ["", "é"])
def test_starting_the_api_with_a_private_key_reports_false_once(
    suffix: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Any other key, non-ASCII included, is reported as false, and the API still starts and answers."""
    key = secrets.token_hex(32) + suffix
    monkeypatch.setenv("SECRET_KEY", key)

    with caplog.at_level(logging.INFO), TestClient(lambda_api.build_app()) as client:
        assert client.get("/health").status_code == 200

    (record,) = _check_events(caplog)
    assert record.__dict__["known_literal"] is False
    assert record.__dict__["meets_minimum_length"] is True
    _assert_nothing_derived(record, key)


@pytest.mark.parametrize(
    ("key", "long_enough"),
    [
        ("k" * (MINIMUM_KEY_BYTES - 1), False),
        ("k" * MINIMUM_KEY_BYTES, True),
        ("é" * (MINIMUM_KEY_BYTES // 2), True),
    ],
)
def test_the_minimum_length_is_reported_in_bytes_and_a_short_key_still_starts(
    key: str, long_enough: bool, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """One byte short answers no, 32 bytes answers yes however few characters hold them, and the API starts."""
    monkeypatch.setenv("SECRET_KEY", key)

    with caplog.at_level(logging.INFO), TestClient(lambda_api.build_app()) as client:
        assert client.get("/health").status_code == 200

    (record,) = _check_events(caplog)
    assert record.__dict__["meets_minimum_length"] is long_enough
    _assert_nothing_derived(record, key)


def test_a_function_that_requires_no_secret_key_reports_nothing(caplog: pytest.LogCaptureFixture) -> None:
    """A domain that declares no `SECRET_KEY` may lack the grant to read it, so it is not checked."""
    with caplog.at_level(logging.INFO), TestClient(build_domain_app("workspaces")):
        pass

    assert _check_events(caplog) == []


@pytest.mark.filterwarnings("ignore:SECRET_KEY is empty")
def test_an_unset_key_is_not_reported_as_safe(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """With no key there is nothing to compare, so the event says so rather than claiming a false."""
    monkeypatch.setenv("SECRET_KEY", "")
    monkeypatch.setattr(settings, "SECRET_KEY_SETTING", "")

    with caplog.at_level(logging.INFO), TestClient(build_domain_app("admin")):
        pass

    (record,) = _check_events(caplog)
    assert [record.__dict__[answer] for answer in ANSWERS] == [COULD_NOT_CHECK, COULD_NOT_CHECK]


def test_a_failing_check_reports_could_not_check_and_the_api_still_starts(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """An error quoting the key is dropped: one fixed event is logged and the API answers."""
    key = secrets.token_hex(32)
    monkeypatch.setenv("SECRET_KEY", key)

    def refuse(_left: bytes, _right: bytes) -> bool:
        """Fail the comparison with an error that quotes the key."""
        raise ValueError(f"cannot compare {key}")

    monkeypatch.setattr("app.common.core.secret_key_check.hmac.compare_digest", refuse)

    with caplog.at_level(logging.INFO), TestClient(lambda_api.build_app()) as client:
        assert client.get("/health").status_code == 200

    (record,) = _check_events(caplog)
    assert record.__dict__["known_literal"] == COULD_NOT_CHECK
    _assert_nothing_derived(record, key)
    assert key not in caplog.text


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize("key", [*KNOWN_SECRET_KEY_LITERALS, "k" * (MINIMUM_KEY_BYTES - 1)])
def test_a_deployed_environment_refuses_an_unsafe_key_after_reporting_it(
    environment: str, key: str, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A published or short key stops startup, with the event logged first and no key in the error."""
    monkeypatch.setenv("SECRET_KEY", key)
    monkeypatch.setattr(settings, "environment", environment)

    with (
        caplog.at_level(logging.INFO),
        pytest.raises(UnsafeSecretKeyError) as refused,
        TestClient(build_domain_app("admin")),
    ):
        pass

    assert len(_check_events(caplog)) == 1
    assert key not in str(refused.value)


@pytest.mark.parametrize("environment", ["staging", "production"])
def test_a_deployed_environment_starts_on_a_private_key(environment: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A private key of the minimum length starts normally."""
    monkeypatch.setenv("SECRET_KEY", secrets.token_hex(MINIMUM_KEY_BYTES // 2))
    monkeypatch.setattr(settings, "environment", environment)

    with TestClient(build_domain_app("admin")):
        pass


def test_a_deployed_function_that_requires_no_secret_key_is_not_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """A function that never reads the key starts whatever the key is."""
    monkeypatch.setenv("SECRET_KEY", KNOWN_SECRET_KEY_LITERALS[0])
    monkeypatch.setattr(settings, "environment", "production")

    with TestClient(build_domain_app("workspaces")):
        pass


def test_every_key_committed_for_ci_and_tests_is_a_known_literal() -> None:
    """A throwaway key added to the workflow or a conftest must join the known set."""
    sources = [".github/workflows/ci.yml", "backend/tests/conftest.py", "backend/e2e/conftest.py"]
    committed = [set(PUBLISHED_KEY.findall((REPOSITORY / source).read_text())) for source in sources]

    assert all(committed)
    assert set().union(*committed) == set(KNOWN_SECRET_KEY_LITERALS)
