"""Counting the work a parser does, so a growth test does not depend on a clock.

A clock also counts whatever else the machine is doing, so a ratio of two timings fails
on a busy runner. The steps counted here are the same on every run: one for each
instruction a backtracking matcher executes, and one for each line or character that
reading, copying or shifting touches.
"""

from __future__ import annotations

import importlib
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from types import ModuleType, SimpleNamespace
from typing import Any, SupportsIndex, overload

import pytest

_parser: Any = importlib.import_module("re._parser")

CharTest = Callable[[str], bool]
PlaceTest = Callable[[str, int], bool]


@dataclass
class Steps:
    """A running total of the work done."""

    total: int = 0


@dataclass(frozen=True)
class _Char:
    """Consume one character that passes the test."""

    test: CharTest


@dataclass(frozen=True)
class _Place:
    """Go on only where the position passes the test, consuming nothing."""

    test: PlaceTest


@dataclass(frozen=True)
class _Look:
    """Go on only if the program does, or does not, match `behind` characters back."""

    program: list[_Instruction]
    behind: int
    wanted: bool


@dataclass(frozen=True)
class _Atomic:
    """Consume what the program matches, with no way back into it."""

    program: list[_Instruction]


@dataclass
class _Split:
    """Try the next instruction, keeping `other` to come back to."""

    other: int = field(default=-1)


@dataclass(frozen=True)
class _Jump:
    """Go to another instruction."""

    target: int


_Instruction = _Char | _Place | _Look | _Atomic | _Split | _Jump

_CATEGORIES: dict[str, CharTest] = {
    "CATEGORY_SPACE": str.isspace,
    "CATEGORY_NOT_SPACE": lambda char: not char.isspace(),
    "CATEGORY_DIGIT": str.isdecimal,
}


def _is_word(text: str, index: int) -> bool:
    """Whether the character at `index` exists and is a word character."""
    return 0 <= index < len(text) and (text[index].isalnum() or text[index] == "_")


_PLACES: dict[str, PlaceTest] = {
    "AT_BEGINNING": lambda text, at: at == 0,
    "AT_END": lambda text, at: at == len(text) or (at == len(text) - 1 and text[at] == "\n"),
    "AT_BOUNDARY": lambda text, at: _is_word(text, at - 1) != _is_word(text, at),
}


def _char_test(items: list[tuple[Any, Any]], ignore_case: bool) -> CharTest:
    """The test for one character class, as the standard parser describes it."""
    negated = str(items[0][0]) == "NEGATE"
    tests: list[CharTest] = []
    for op, value in items[1:] if negated else items:
        match str(op):
            case "LITERAL":
                tests.append(lambda char, low=value, high=value: low <= ord(char) <= high)
            case "RANGE":
                tests.append(lambda char, low=value[0], high=value[1]: low <= ord(char) <= high)
            case "CATEGORY":
                tests.append(_CATEGORIES[str(value)])
            case name:
                raise NotImplementedError(name)

    def passes(char: str) -> bool:
        """Whether the class accepts the character, in either case when case is ignored."""
        cases = (char, char.swapcase()) if ignore_case else (char,)
        return any(test(case) for test in tests for case in cases if len(case) == 1) != negated

    return passes


def _emit(tree: Any, program: list[_Instruction], ignore_case: bool) -> None:
    """Append the instructions for a parsed pattern to `program`."""
    for op, value in tree:
        match str(op):
            case "LITERAL":
                program.append(_Char(_char_test([(op, value)], ignore_case)))
            case "IN":
                program.append(_Char(_char_test(value, ignore_case)))
            case "AT":
                program.append(_Place(_PLACES[str(value)]))
            case "SUBPATTERN":
                _emit(value[3], program, ignore_case)
            case "ATOMIC_GROUP":
                program.append(_Atomic(_program(value, ignore_case)))
            case "POSSESSIVE_REPEAT":
                inner: list[_Instruction] = []
                _emit_repeat(value, inner, ignore_case)
                program.append(_Atomic(inner))
            case "MAX_REPEAT":
                _emit_repeat(value, program, ignore_case)
            case "BRANCH":
                _emit_branches(value[1], program, ignore_case)
            case "ASSERT" | "ASSERT_NOT" as name:
                direction, body = value
                behind = body.getwidth()[1] if direction < 0 else 0
                program.append(_Look(_program(body, ignore_case), behind, name == "ASSERT"))
            case name:
                raise NotImplementedError(name)


def _program(tree: Any, ignore_case: bool) -> list[_Instruction]:
    """The instructions for a parsed pattern on its own."""
    program: list[_Instruction] = []
    _emit(tree, program, ignore_case)
    return program


def _emit_repeat(value: tuple[Any, Any, Any], program: list[_Instruction], ignore_case: bool) -> None:
    """Append a greedy repeat, whose body must consume at least one character."""
    least, most, body = value
    if body.getwidth()[0] == 0:
        raise NotImplementedError("a repeat whose body can be empty")
    for _ in range(least):
        _emit(body, program, ignore_case)
    if most == _parser.MAXREPEAT:
        start = len(program)
        split = _Split()
        program.append(split)
        _emit(body, program, ignore_case)
        program.append(_Jump(start))
        split.other = len(program)
        return
    splits: list[_Split] = []
    for _ in range(most - least):
        splits.append(_Split())
        program.append(splits[-1])
        _emit(body, program, ignore_case)
    for split in splits:
        split.other = len(program)


def _emit_branches(branches: list[Any], program: list[_Instruction], ignore_case: bool) -> None:
    """Append alternatives, tried in the order they are written."""
    jumps: list[int] = []
    for branch in branches[:-1]:
        split = _Split()
        program.append(split)
        _emit(branch, program, ignore_case)
        jumps.append(len(program))
        program.append(_Jump(-1))
        split.other = len(program)
    _emit(branches[-1], program, ignore_case)
    for at in jumps:
        program[at] = _Jump(len(program))


def _run(program: list[_Instruction], text: str, position: int, steps: Steps) -> int | None:
    """Where the program's match from `position` ends, or `None`, adding each instruction to `steps`."""
    waiting = [(0, position)]
    while waiting:
        counter, at = waiting.pop()
        while counter < len(program):
            steps.total += 1
            instruction = program[counter]
            counter += 1
            match instruction:
                case _Char(test):
                    if at >= len(text) or not test(text[at]):
                        break
                    at += 1
                case _Place(test):
                    if not test(text, at):
                        break
                case _Look(inner, behind, wanted):
                    matched = at >= behind and _run(inner, text, at - behind, steps) is not None
                    if matched != wanted:
                        break
                case _Atomic(inner):
                    end = _run(inner, text, at, steps)
                    if end is None:
                        break
                    at = end
                case _Split(other):
                    waiting.append((other, at))
                case _Jump(target):
                    counter = target
        else:
            return at
    return None


class CountingPattern:
    """A compiled pattern that answers as `re` does and counts the steps a backtracking matcher takes.

    Each answer comes from `re`. The counted match is checked against it, so a count can
    never describe a different pattern from the one under test.
    """

    def __init__(self, pattern: re.Pattern[str], steps: Steps) -> None:
        """Translate the pattern into instructions.

        Args:
            pattern: The pattern to stand in for.
            steps: The total to add to.
        """
        self._pattern = pattern
        self._steps = steps
        self._program = _program(_parser.parse(pattern.pattern, pattern.flags), bool(pattern.flags & re.IGNORECASE))

    def match(self, text: str, position: int = 0) -> re.Match[str] | None:
        """Match at `position`, as `re.Pattern.match` does."""
        text = str(text)
        found = self._pattern.match(text, position)
        end = _run(self._program, text, position, self._steps)
        assert end == (found.end() if found else None)
        return found

    def search(self, text: str, position: int = 0) -> re.Match[str] | None:
        """Find the first match from `position` on, as `re.Pattern.search` does."""
        text = str(text)
        found = self._pattern.search(text, position)
        for start in range(position, len(text) + 1):
            end = _run(self._program, text, start, self._steps)
            if end is not None:
                assert found is not None and found.span() == (start, end)
                return found
        assert found is None
        return None

    def finditer(self, text: str) -> Iterator[re.Match[str]]:
        """Find each match in turn, as `re.Pattern.finditer` does for a pattern that is never empty."""
        position = 0
        while (found := self.search(text, position)) is not None:
            yield found
            position = found.end()


def count_pattern_steps(monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> Steps:
    """Count the steps of every pattern a module holds or compiles, until the test ends.

    Args:
        monkeypatch: The test's patcher.
        module: A module that imports `re` as a whole.

    Returns:
        The total, which grows as the module matches text.
    """
    steps = Steps()

    def compile_counting(pattern: str, flags: int = 0) -> CountingPattern:
        """Compile a pattern that counts its steps."""
        return CountingPattern(re.compile(pattern, flags), steps)

    for name, value in list(vars(module).items()):
        if isinstance(value, re.Pattern):
            monkeypatch.setattr(module, name, CountingPattern(value, steps))
    monkeypatch.setattr(
        module, "re", SimpleNamespace(compile=compile_counting, escape=re.escape, IGNORECASE=re.IGNORECASE)
    )
    return steps


class _CountingLines(list[str]):
    """Lines that count each one read, copied or shifted along."""

    def __init__(self, lines: list[str], steps: Steps) -> None:
        """Hold the lines and the total to add to."""
        super().__init__(lines)
        self._steps = steps

    def __iter__(self) -> Iterator[str]:
        """Read the lines in order, counting each."""
        for line in super().__iter__():
            self._steps.total += 1
            yield line

    @overload
    def __getitem__(self, index: SupportsIndex) -> str: ...

    @overload
    def __getitem__(self, index: slice) -> _CountingLines: ...

    def __getitem__(self, index: SupportsIndex | slice) -> str | _CountingLines:
        """Read one line, or copy several, counting each."""
        if isinstance(index, slice):
            copied = _CountingLines(super().__getitem__(index), self._steps)
            self._steps.total += len(copied)
            return copied
        self._steps.total += 1
        return super().__getitem__(index)

    def _count_from(self, index: int) -> None:
        """Count every line from `index` on, which a change there moves along."""
        start = index if index >= 0 else len(self) + index
        self._steps.total += max(len(self) - max(start, 0), 1)

    def pop(self, index: SupportsIndex = -1, /) -> str:
        """Take a line out, counting it and the lines after it."""
        self._count_from(index.__index__())
        return super().pop(index)

    def insert(self, index: SupportsIndex, line: str, /) -> None:
        """Put a line in, counting it and the lines after it."""
        self._count_from(index.__index__())
        super().insert(index, line)

    def remove(self, line: str, /) -> None:
        """Take out the first line equal to this one, counting every line."""
        self._count_from(0)
        super().remove(line)

    def __delitem__(self, index: SupportsIndex | slice, /) -> None:
        """Delete lines, counting from the first one deleted."""
        self._count_from(index.indices(len(self))[0] if isinstance(index, slice) else index.__index__())
        super().__delitem__(index)


class CountingText(str):
    """Text that counts each character copied out of it, and each of its lines read, copied or shifted."""

    steps: Steps

    def __new__(cls, text: str, steps: Steps) -> CountingText:
        """Hold the text and the total to add to.

        Args:
            text: The text itself.
            steps: The total to add to.

        Returns:
            The counting text.
        """
        counting = super().__new__(cls, text)
        counting.steps = steps
        return counting

    def _copied(self, text: str) -> CountingText:
        """Count the characters of a copy, which counts in turn."""
        self.steps.total += max(len(text), 1)
        return CountingText(text, self.steps)

    def __getitem__(self, index: SupportsIndex | slice) -> CountingText:
        """Copy one character or several."""
        return self._copied(super().__getitem__(index))

    def strip(self, chars: str | None = None, /) -> CountingText:
        """Copy the text without its ends."""
        return self._copied(super().strip(chars))

    def lstrip(self, chars: str | None = None, /) -> CountingText:
        """Copy the text without its start."""
        return self._copied(super().lstrip(chars))

    def rstrip(self, chars: str | None = None, /) -> CountingText:
        """Copy the text without its end."""
        return self._copied(super().rstrip(chars))

    def removeprefix(self, prefix: str, /) -> CountingText:
        """Copy the text without a prefix."""
        return self._copied(super().removeprefix(prefix))

    def removesuffix(self, suffix: str, /) -> CountingText:
        """Copy the text without a suffix."""
        return self._copied(super().removesuffix(suffix))

    def splitlines(self, keepends: bool = False) -> list[str]:
        """Split into lines that count each one read, copied or shifted."""
        return _CountingLines(super().splitlines(keepends), self.steps)
