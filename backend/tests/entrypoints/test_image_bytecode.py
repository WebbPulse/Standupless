"""The per-domain image ships compiled bytecode for every module a cold start imports.

A Lambda image's filesystem is read-only, so without `.pyc` files in the image every
cold start compiles the whole virtualenv and `app/` from source, which on the 512 MB
domain functions roughly doubled Init Duration. The bytecode is hash-checked rather
than timestamp-checked, so it stays valid whatever mtimes the image layers carry.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

DOCKERFILE = Path(__file__).resolve().parents[2] / "Dockerfile"


def _runtime_instructions() -> List[Tuple[str, str]]:
    """The runtime stage's instructions, joined across line continuations.

    Returns:
        `(keyword, arguments)` pairs in order, from the `FROM ... AS runtime` line on.
    """
    logical: List[str] = []
    pending = ""
    for raw in DOCKERFILE.read_text().splitlines():
        line = raw.strip()
        if not pending and (not line or line.startswith("#")):
            continue
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        logical.append(pending + line)
        pending = ""
    start = next(
        index for index, line in enumerate(logical) if line.upper().startswith("FROM") and line.endswith("AS runtime")
    )
    pairs: List[Tuple[str, str]] = []
    for line in logical[start:]:
        keyword, _, arguments = line.partition(" ")
        pairs.append((keyword.upper(), arguments.strip()))
    return pairs


def _compile_step() -> Tuple[int, List[str]]:
    """The runtime stage's `compileall` step.

    Returns:
        Its position among the runtime instructions and its argument list.
    """
    for index, (keyword, arguments) in enumerate(_runtime_instructions()):
        if keyword == "RUN" and "compileall" in arguments:
            return index, shlex.split(arguments)
    raise AssertionError("the runtime stage compiles no bytecode")


def test_the_runtime_stage_compiles_the_venv_and_app_after_copying_them() -> None:
    """Both copied trees are compiled, hash-checked, after the last COPY that writes them."""
    position, argv = _compile_step()
    instructions = _runtime_instructions()
    last_copy = max(index for index, (keyword, _) in enumerate(instructions) if keyword == "COPY")

    assert position > last_copy
    assert argv[1:3] == ["-m", "compileall"]
    assert argv[argv.index("--invalidation-mode") + 1] == "unchecked-hash"
    assert {"/opt/venv", "/var/task/app"} <= set(argv)


def test_no_later_step_deletes_the_bytecode() -> None:
    """Nothing after the compile step removes `.pyc` files or `__pycache__` directories."""
    position, _ = _compile_step()
    later = " ".join(arguments for keyword, arguments in _runtime_instructions()[position + 1 :] if keyword == "RUN")

    assert ".pyc" not in later
    assert "__pycache__" not in later


def test_hash_checked_bytecode_is_imported_without_reading_the_source(tmp_path: Path) -> None:
    """A module compiled the image's way imports from its `.pyc` even after its source changes."""
    package = tmp_path / "probe"
    package.mkdir()
    source = package / "__init__.py"
    source.write_text("VALUE = 1\n")
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPYCACHEPREFIX"}
    subprocess.run(
        [sys.executable, "-m", "compileall", "-q", "--invalidation-mode", "unchecked-hash", str(package)],
        env=env,
        check=True,
        capture_output=True,
    )
    source.write_text("VALUE = 2\n")

    result = subprocess.run(
        [sys.executable, "-c", "import probe; print(probe.VALUE)"],
        cwd=tmp_path,
        env={**env, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.strip() == "1"
