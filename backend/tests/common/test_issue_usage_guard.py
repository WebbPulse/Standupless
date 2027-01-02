"""Nothing adds, frees or removes an issue row except `app.common.issue_usage`.

A new code path that writes an issue straight through the repository would skip the
free plan's issue cap, or leave its count wrong. This reads every module in `app`
and names the line that does.
"""

from __future__ import annotations

import ast
from pathlib import Path

import app

ROOT = Path(app.__file__).parent

GATEWAY = ROOT / "common" / "issue_usage.py"

REPOSITORY = ROOT / "common" / "db" / "dynamo" / "issues.py"

COUNTED_WRITES = frozenset(
    {
        "create",
        "create_action",
        "restore",
        "restore_action",
        "unarchive",
        "unarchive_action",
        "archive",
        "archive_action",
        "soft_delete",
        "soft_delete_action",
        "delete",
        "delete_live_action",
        "reimport_action",
    }
)


def reimports(tree: ast.AST) -> list[int]:
    """The lines that replace a row as an importer's re-run, which can archive an issue or bring one back."""
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "replace"
        and any(keyword.arg == "keep_import_batch" for keyword in node.keywords)
    ]


def direct_writes(source: str) -> list[int]:
    """The lines of one module that reach a counted write on an `issues` repository, called or passed around."""
    tree = ast.parse(source)
    aliases = {"issues"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Attribute) and node.value.attr == "issues":
            aliases.update(target.id for target in node.targets if isinstance(target, ast.Name))
    return reimports(tree) + [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr in COUNTED_WRITES
        and (
            (isinstance(node.value, ast.Attribute) and node.value.attr == "issues")
            or (isinstance(node.value, ast.Name) and node.value.id in aliases)
        )
    ]


def test_every_issue_write_goes_through_the_cap() -> None:
    """No module but the gateway writes an issue's existence, so no new path can pass the cap."""
    found = [
        f"{path.relative_to(ROOT.parent)}:{line}"
        for path in sorted(ROOT.rglob("*.py"))
        if path not in (GATEWAY, REPOSITORY)
        for line in direct_writes(path.read_text(encoding="utf-8"))
    ]

    assert found == [], "Write issues through app.common.issue_usage, which holds the plan's issue cap"


def test_the_guard_sees_a_direct_write_however_it_is_reached() -> None:
    """A call, an alias and a bare method reference are all caught, and a read is not."""
    assert direct_writes("repositories.issues.create(issue)") == [1]
    assert direct_writes("rows = repositories.issues\nrows.unarchive(issue)") == [2]
    assert direct_writes("write = self.repositories.issues.restore") == [1]
    assert direct_writes("repositories.issues.replace(updated, keep_import_batch=True)") == [1]
    assert direct_writes("repositories.issues.get(workspace_id, issue_id)") == []
    assert direct_writes("repositories.issues.replace(updated)") == []
