"""Log fields keep their values: none is named like a credential.

`JsonFormatter` masks any extra whose name reads as a credential, such as `code`,
`state` or anything containing `token`, whatever the value is. A field named that
way logs as `[redacted]` and is useless to whoever reads the log.
"""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path

from webbpulse.logging import JsonFormatter
from webbpulse.url_redaction import is_sensitive_name

APP = Path(__file__).resolve().parents[2] / "app"


def _extra_names(tree: ast.AST) -> list[tuple[int, str]]:
    """The line and name of every literal key in a module's `extra=` arguments.

    Args:
        tree: The parsed module.

    Returns:
        One pair for each string key, nested dictionaries included.
    """
    return [
        (key.lineno, key.value)
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        for keyword in call.keywords
        if keyword.arg == "extra"
        for node in ast.walk(keyword.value)
        if isinstance(node, ast.Dict)
        for key in node.keys
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    ]


def test_no_log_extra_is_named_like_a_credential() -> None:
    """Every literal `extra=` key in the app survives the formatter's masking."""
    names = {
        f"{path.relative_to(APP)}:{line}": name
        for path in sorted(APP.rglob("*.py"))
        for line, name in _extra_names(ast.parse(path.read_text(encoding="utf-8")))
    }

    assert names
    assert {where: name for where, name in names.items() if is_sensitive_name(name)} == {}


def test_the_secret_key_check_outcome_stays_readable() -> None:
    """The start-up check's outcome is logged as it is, not masked."""
    record = logging.makeLogRecord({"msg": "checked", "known_literal": False})

    assert json.loads(JsonFormatter().format(record))["known_literal"] is False
