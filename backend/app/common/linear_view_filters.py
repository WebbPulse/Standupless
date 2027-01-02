"""Turn a Linear view's saved filter into a Standupless one, or say exactly what has no equivalent.

Linear stores a view's filter as its `IssueFilter` input: an object whose fields
must all hold, each field a comparator or a nested filter, with `and` and `or`
lists at every level. Only the fields, operators and nestings named here are
translated. Anything else, a key Linear adds later included, raises `Blocked`
with its path, so no condition is ever dropped and no view is created wider than
it was in Linear.

Values are Linear ids, which `ViewReferences` maps to what the import wrote. Two
Linear values can land on one Standupless value, such as two workflow states on
one status; a condition naming only one of them would match the other's issues
too, so it blocks the view as well.

Linear does not match an unset field against an exclusion, where Standupless
does, so an exclusion on a field that may be unset excludes `none` too.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal, Protocol, Union

from app.common.api.schemas.views import MAX_FILTER_GROUPS, MAX_GROUP_DEPTH

StoredFilter = dict[str, Any]
"""A filter as a saved view stores it: field names to lists or strings, and nested `groups`."""

Match = Literal["all", "any"]

UNSET = "none"

EXCLUDED_KEYS: dict[str, str] = {"team_id_in": "team_id_not"}
"""The none-of key of a field whose any-of key has no `_not` form of its own."""

PRIORITY_NAMES: dict[int, str] = {0: "none", 1: "urgent", 2: "high", 3: "medium", 4: "low"}

DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

MIDNIGHT = re.compile(r"^(\d{4}-\d{2}-\d{2})T00:00(?::00(?:\.0+)?)?(?:Z|\+00:00)$")


class Blocked(Exception):
    """One part of a Linear view that Standupless cannot express, and where it is.

    Attributes:
        path: The filter's path, such as `state.type.eq`, or empty for the view itself.
        reason: Why it cannot be carried over, as the end of a sentence.
    """

    def __init__(self, path: str, reason: str) -> None:
        """Keep the path and reason, and read as both."""
        super().__init__(f"{path} {reason}".strip())
        self.path = path
        self.reason = reason


@dataclass(frozen=True)
class ViewState:
    """One Linear workflow state of an imported team, and the status its issues were given."""

    linear_id: str
    name: str
    type: str
    status_id: str
    category: str
    team_id: str
    shared: bool = False


@dataclass(frozen=True)
class ViewLabel:
    """One Linear label and the Standupless labels its issues were given, one per team that has it."""

    linear_id: str
    is_group: bool
    label_ids: frozenset[str]
    shared: bool = False


class ViewReferences(Protocol):
    """What one view's Linear ids became, limited to the imported teams the view can list."""

    @property
    def pinned(self) -> bool:
        """Whether the view belongs to one team, which its filter is then held to."""
        ...

    def teams(self) -> Mapping[str, str]:
        """The Standupless team id of every imported Linear team, by Linear id."""
        ...

    def states(self) -> Iterable[ViewState]:
        """Every workflow state of the teams the view can list."""
        ...

    def labels(self) -> Iterable[ViewLabel]:
        """Every Linear label that can be on an issue the view can list."""
        ...

    def person(self, linear_id: str) -> str | None:
        """The member a Linear user is, or `None`."""
        ...

    def project(self, linear_id: str) -> str | None:
        """The project a Linear project became, or `None`."""
        ...

    def milestone(self, linear_id: str) -> str | None:
        """The milestone a Linear project milestone became, or `None`."""
        ...

    def cycle(self, linear_id: str) -> str | None:
        """The cycle a Linear cycle became, or `None`."""
        ...

    def estimates(self, value: float) -> list[str] | None:
        """The estimates a Linear one became on each team's scale, or `None` when a scale lacks it."""
        ...


@dataclass(frozen=True)
class Leaf:
    """One condition on one field.

    Attributes:
        family: The field, which one level of a filter can hold one condition on.
        entries: The stored filter keys the condition sets.
    """

    family: str
    entries: StoredFilter


@dataclass(frozen=True)
class Node:
    """Several conditions that must all hold, or of which any may."""

    match: Match
    parts: tuple[Condition, ...]


Condition = Union[Leaf, Node]

EVERYTHING = Node("all", ())


def translate(filter_data: Any, references: ViewReferences) -> StoredFilter:
    """Translate one Linear issue filter whole.

    Args:
        filter_data: The view's `filterData`.
        references: What the Linear ids in it became.

    Returns:
        The filter a saved view stores, empty when the Linear view lists every issue.

    Raises:
        Blocked: When any part of it has no exact equivalent.
    """
    condition = _simplified(_Translator(references).issue(filter_data, ""))
    if isinstance(condition, Node) and condition.match == "all":
        return _level(condition.parts, "all", 0)
    return _level((condition,), "all", 0)


def _simplified(condition: Condition) -> Condition:
    """The same condition with nested nodes of one kind merged and single-part nodes unwrapped."""
    if isinstance(condition, Leaf):
        return condition
    parts: list[Condition] = []
    for raw in condition.parts:
        part = _simplified(raw)
        if isinstance(part, Node) and (part.match == condition.match or not part.parts):
            parts.extend(part.parts)
        else:
            parts.append(part)
    return parts[0] if len(parts) == 1 else Node(condition.match, tuple(parts))


def _level(parts: Iterable[Condition], match: Match, depth: int) -> StoredFilter:
    """One level of a stored filter, a second condition on a field moving into a group of its own."""
    level: StoredFilter = {} if match == "all" else {"match": match}
    held: set[str] = set()
    groups: list[StoredFilter] = []
    for part in parts:
        if isinstance(part, Node):
            groups.append(_level(part.parts, part.match, depth + 1))
        elif part.family not in held:
            held.add(part.family)
            level.update(part.entries)
        elif match == "any" and _listed(part, level):
            level[part.family] = list(dict.fromkeys([*level[part.family], *part.entries[part.family]]))
        else:
            groups.append(_level((part,), "all", depth + 1))
    if len(groups) > MAX_FILTER_GROUPS:
        raise Blocked("", f"has more than {MAX_FILTER_GROUPS} groups of conditions on one level")
    if depth > MAX_GROUP_DEPTH:
        raise Blocked("", f"nests its conditions more than {MAX_GROUP_DEPTH} groups deep")
    if groups:
        level["groups"] = groups
    return level


def _listed(part: Leaf, level: StoredFilter) -> bool:
    """Whether a condition and the one its field already has are both plain any-of lists, which join into one."""
    name = part.family
    return set(part.entries) == {name} and isinstance(level.get(name), list)


def _leaf(family: str, values: Iterable[str], *, excluded: bool = False) -> Leaf:
    """A condition that a field is one of some values, or none of them."""
    name = EXCLUDED_KEYS.get(family, f"{family}_not") if excluded else family
    return Leaf(family, {name: list(dict.fromkeys(values))})


def _at(path: str, key: str) -> str:
    """The path of a key under another."""
    return f"{path}.{key}" if path else key


def _fields(value: Any, path: str) -> dict[str, Any]:
    """A filter or comparator as its keys, blocking anything that is not a filled object."""
    if not isinstance(value, dict) or not value:
        raise Blocked(path, "is not a condition Standupless can read")
    return {str(key): entry for key, entry in value.items()}


def _items(value: Any, path: str) -> list[Any]:
    """A list of nested filters, blocking anything else."""
    if not isinstance(value, list):
        raise Blocked(path, "is not a list of conditions")
    return value


def _unsupported(path: str) -> Blocked:
    """The refusal of a key or operator with no equivalent."""
    return Blocked(path, "has no Standupless equivalent")


def _strings(operator: str, value: Any, path: str) -> list[str]:
    """The values an equality operator names: one string, or for `in` and `nin` a filled list of them."""
    found = value if operator in ("in", "nin") else [value]
    if not isinstance(found, list) or not found or not all(isinstance(item, str) and item for item in found):
        raise Blocked(path, "does not name any value")
    return list(found)


def _number(value: Any, path: str) -> float:
    """One number of a comparator."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise Blocked(path, "is not a number")
    return float(value)


NUMBER_TESTS: dict[str, Callable[[float, float], bool]] = {
    "eq": lambda held, wanted: held == wanted,
    "neq": lambda held, wanted: held != wanted,
    "lt": lambda held, wanted: held < wanted,
    "lte": lambda held, wanted: held <= wanted,
    "gt": lambda held, wanted: held > wanted,
    "gte": lambda held, wanted: held >= wanted,
}

EQUALITY = ("eq", "in", "neq", "nin")

EXCLUSIONS = ("neq", "nin")


def _all(parts: Iterable[Condition]) -> Condition:
    """Every one of several conditions."""
    return Node("all", tuple(parts))


class _Translator:
    """Walks one Linear filter, with what its ids became at hand."""

    def __init__(self, references: ViewReferences) -> None:
        """Keep the references every named value is looked up in."""
        self._references = references
        self._handlers: dict[str, Callable[[Any, str], Condition]] = {
            "state": self._state,
            "labels": self._labels,
            "priority": self._priority,
            "estimate": self._estimate,
            "dueDate": self._due_date,
            "createdAt": self._created_at,
            "team": self._team,
            "assignee": self._assignee,
            "project": self._project,
            "projectMilestone": self._milestone,
            "cycle": self._cycle,
            "parent": self._parent,
        }

    def issue(self, value: Any, path: str) -> Condition:
        """An issue filter: each of its fields, and its `and` and `or` lists, must hold."""
        if not isinstance(value, dict):
            raise Blocked(path, "is not a filter Standupless can read")
        parts: list[Condition] = []
        for key, entry in value.items():
            where = _at(path, str(key))
            if key in ("and", "or"):
                parts.append(self._combined(str(key), entry, where, self.issue))
            elif key == "creator":
                raise Blocked(where, "can name the person who ran the import on issues someone else created in Linear")
            elif key in self._handlers:
                parts.append(self._handlers[key](entry, where))
            else:
                raise _unsupported(where)
        return _all(parts)

    def _combined(self, key: str, value: Any, path: str, read: Callable[[Any, str], Condition]) -> Condition:
        """An `and` or `or` list, each entry read by `read`. An empty list adds no condition."""
        parts = [read(item, f"{path}[{index}]") for index, item in enumerate(_items(value, path))]
        if key == "and" or not parts:
            return _all(parts)
        for index, part in enumerate(parts):
            if _simplified(part) == EVERYTHING:
                raise Blocked(f"{path}[{index}]", "is empty")
        return Node("any", tuple(parts))

    def _relation(
        self,
        value: Any,
        path: str,
        family: str,
        find: Callable[[str], str | None],
        *,
        flags: Mapping[str, str] | None = None,
        nullable: bool = True,
        closed: Callable[[list[str], str], None] | None = None,
    ) -> Condition:
        """A condition on the one record an issue points at: by id, unset or not, or by a flag.

        Args:
            value: The nested Linear filter.
            path: Its path.
            family: The Standupless field it becomes.
            find: The Standupless id a Linear id became.
            flags: Linear's boolean fields with a Standupless value of the same meaning when true.
            nullable: Whether an issue may have none.
            closed: A check of the named Linear ids, which raises when they cannot be told from others.
        """
        fields = _fields(value, path)
        if "null" in fields:
            where = _at(path, "null")
            if len(fields) > 1 or not nullable or not isinstance(fields["null"], bool):
                raise _unsupported(where)
            return _leaf(family, [UNSET], excluded=not fields["null"])

        def nested(item: Any, where: str) -> Condition:
            """One entry of an `and` or `or` list on the same relation."""
            return self._relation(item, where, family, find, flags=flags, nullable=nullable, closed=closed)

        parts: list[Condition] = []
        for key, entry in fields.items():
            where = _at(path, key)
            if key in ("and", "or"):
                parts.append(self._combined(key, entry, where, nested))
            elif key == "id":
                parts.extend(self._ids(entry, where, family, find, nullable, closed))
            elif flags and key in flags and _fields(entry, where) == {"eq": True}:
                parts.append(_leaf(family, [flags[key]]))
            else:
                raise _unsupported(where)
        return _all(parts)

    def _ids(
        self,
        value: Any,
        path: str,
        family: str,
        find: Callable[[str], str | None],
        nullable: bool,
        closed: Callable[[list[str], str], None] | None,
    ) -> list[Condition]:
        """An id comparator as any-of and none-of conditions, every id looked up."""
        parts: list[Condition] = []
        for operator, entry in _fields(value, path).items():
            where = _at(path, operator)
            if operator not in EQUALITY:
                raise _unsupported(where)
            linear_ids = _strings(operator, entry, where)
            if closed is not None:
                closed(linear_ids, where)
            found: list[str] = []
            for linear_id in linear_ids:
                row_id = find(linear_id)
                if row_id is None:
                    raise Blocked(where, "names something the import did not bring over")
                found.append(row_id)
            excluded = operator in EXCLUSIONS
            parts.append(_leaf(family, [*found, UNSET] if excluded and nullable else found, excluded=excluded))
        return parts

    def _team(self, value: Any, path: str) -> Condition:
        """The issue's team, which must be an imported one that no other Linear team was imported into."""
        teams = self._references.teams()

        def closed(linear_ids: list[str], where: str) -> None:
            """Refuse a team whose Standupless team also holds issues of a Linear team not named."""
            targets = {teams[linear_id] for linear_id in linear_ids if linear_id in teams}
            if any(target in targets and linear_id not in linear_ids for linear_id, target in teams.items()):
                raise Blocked(where, "names a team that shares its Standupless team with another Linear team")

        return self._relation(value, path, "team_id_in", teams.get, nullable=False, closed=closed)

    def _assignee(self, value: Any, path: str) -> Condition:
        """The issue's assignee, who must be a member."""
        return self._relation(value, path, "assignee_id", self._references.person, flags={"isMe": "me"})

    def _project(self, value: Any, path: str) -> Condition:
        """The issue's project."""
        return self._relation(value, path, "project_id", self._references.project)

    def _milestone(self, value: Any, path: str) -> Condition:
        """The issue's project milestone."""
        return self._relation(value, path, "project_milestone_id", self._references.milestone)

    def _cycle(self, value: Any, path: str) -> Condition:
        """The issue's cycle, by id or as its team's current or next one."""
        flags = {"isActive": "current", "isNext": "next"}
        return self._relation(value, path, "cycle_id", self._references.cycle, flags=flags)

    def _parent(self, value: Any, path: str) -> Condition:
        """Whether the issue is a sub-issue; a named parent issue has no lookup and blocks."""
        if set(_fields(value, path)) != {"null"}:
            raise _unsupported(path)
        return self._relation(value, path, "parent_id", lambda _: None)

    def _state(self, value: Any, path: str) -> Condition:
        """The workflow state, as the statuses or categories its matching states were imported into.

        The filter is run over every state the view can list. A filter on types
        alone becomes status categories when those hold exactly the matching
        states, so it goes on covering statuses added later; any other becomes the
        statuses themselves.
        """
        states = list(self._references.states())
        named: set[str] = set()
        used: set[str] = set()
        test = self._state_test(value, path, named, used)
        if named - {state.linear_id for state in states}:
            raise Blocked(path, "names a status of a team this view cannot list or the import did not bring over")
        inside = [state for state in states if test(state)]
        outside = [state for state in states if not test(state)]
        if not inside:
            raise Blocked(path, "matches no status of the imported teams")
        categories = list(dict.fromkeys(state.category for state in inside))
        if used == {"type"} and not {state.category for state in outside} & set(categories):
            return _leaf("status_category", categories)
        status_ids = {state.status_id for state in inside}
        clash = next((state for state in outside if state.status_id in status_ids), None)
        if clash is not None:
            raise Blocked(path, f"would also match issues that were in {clash.name!r}, which shares a status with it")
        statuses = _leaf("status_id", [state.status_id for state in inside])
        if self._references.pinned or not any(state.shared for state in inside):
            return statuses
        return _all([_leaf("team_id_in", [state.team_id for state in inside]), statuses])

    def _state_test(self, value: Any, path: str, named: set[str], used: set[str]) -> Callable[[ViewState], bool]:
        """A state filter as a test of one state, noting the ids it names and the fields it reads."""
        tests: list[Callable[[ViewState], bool]] = []
        for key, entry in _fields(value, path).items():
            where = _at(path, key)
            if key in ("and", "or"):
                inner = [
                    self._state_test(item, f"{where}[{index}]", named, used)
                    for index, item in enumerate(_items(entry, where))
                ]
                if inner:
                    tests.append(_any_of(inner) if key == "or" else _all_of(inner))
                continue
            if key not in ("id", "name", "type"):
                raise _unsupported(where)
            used.add(key)
            for operator, operand in _fields(entry, where).items():
                inside = _at(where, operator)
                if operator not in EQUALITY:
                    raise _unsupported(inside)
                wanted = _strings(operator, operand, inside)
                if key == "id":
                    named.update(wanted)
                tests.append(_state_field(key, frozenset(wanted), operator in EXCLUSIONS))
        if not tests:
            raise Blocked(path, "is empty")
        return _all_of(tests)

    def _labels(self, value: Any, path: str) -> Condition:
        """The issue's labels: one of some, none of some, or whether it has any.

        A label filter given directly, without `some` or `every`, means at least
        one label matches it. Inside an `and` list that is left alone, since Linear
        does not say whether one label has to meet every entry.
        """
        return self._label_set(value, path, direct=True)

    def _label_set(self, value: Any, path: str, *, direct: bool) -> Condition:
        """One label collection filter, its `id` readable only where that is unambiguous."""
        fields = _fields(value, path)
        parts: list[Condition] = []
        for key, entry in fields.items():
            where = _at(path, key)
            if key in ("and", "or"):
                keep = direct and key == "or" and len(fields) == 1

                def nested(item: Any, inner: str, keep: bool = keep) -> Condition:
                    """One entry of an `and` or `or` list on the same labels."""
                    return self._label_set(item, inner, direct=keep)

                parts.append(self._combined(key, entry, where, nested))
            elif key == "length":
                parts.append(_label_count(entry, where))
            elif key == "id" and direct and len(fields) == 1:
                parts.append(self._label_ids(entry, where, ("eq", "in")))
            elif key in ("some", "every"):
                inner = _fields(entry, where)
                if set(inner) != {"id"}:
                    raise _unsupported(_at(where, next(name for name in inner if name != "id")))
                allowed = ("eq", "in") if key == "some" else EXCLUSIONS
                parts.append(self._label_ids(inner["id"], _at(where, "id"), allowed))
            else:
                raise _unsupported(where)
        return _all(parts)

    def _label_ids(self, value: Any, path: str, allowed: tuple[str, ...]) -> Condition:
        """One operator on label ids, as the Standupless labels those became."""
        fields = _fields(value, path)
        operator, entry = next(iter(fields.items()))
        where = _at(path, operator)
        if len(fields) > 1 or operator not in allowed:
            raise _unsupported(where)
        wanted = set(_strings(operator, entry, where))
        labels = list(self._references.labels())
        picked = [label for label in labels if label.linear_id in wanted]
        if {label.linear_id for label in picked} != wanted or not all(
            label.label_ids or label.is_group for label in picked
        ):
            raise Blocked(where, "names a label no imported issue carries")
        if any(label.is_group for label in picked):
            raise Blocked(where, "names a label group")
        found = {label_id for label in picked for label_id in label.label_ids}
        if any(label.label_ids & found for label in labels if label.linear_id not in wanted):
            raise Blocked(where, "names a label that was imported together with another of the same name")
        if not self._references.pinned and any(label.shared for label in picked):
            raise Blocked(where, "names one team's label, which other Standupless teams use too")
        return _leaf("label_id", sorted(found), excluded=operator in EXCLUSIONS)

    def _priority(self, value: Any, path: str) -> Condition:
        """The priority, a number in Linear, as the names every test on it leaves."""
        kept = dict(PRIORITY_NAMES)
        for operator, entry in _fields(value, path).items():
            where = _at(path, operator)
            if operator in ("in", "nin"):
                numbers = {_number(item, where) for item in _items(entry, where)}
                kept = {held: name for held, name in kept.items() if (held in numbers) == (operator == "in")}
            elif operator in NUMBER_TESTS:
                wanted = _number(entry, where)
                kept = {held: name for held, name in kept.items() if NUMBER_TESTS[operator](held, wanted)}
            else:
                raise _unsupported(where)
        if not kept:
            raise Blocked(path, "matches no priority")
        return _leaf("priority", kept.values())

    def _estimate(self, value: Any, path: str) -> Condition:
        """The estimate by value or unset. Linear's `nin` keeps issues with none, and its `neq` does not."""
        fields = _fields(value, path)
        if "null" in fields:
            if len(fields) > 1 or not isinstance(fields["null"], bool):
                raise _unsupported(_at(path, "null"))
            return _leaf("estimate", [UNSET], excluded=not fields["null"])
        parts: list[Condition] = []
        for operator, entry in fields.items():
            where = _at(path, operator)
            if operator not in EQUALITY:
                raise _unsupported(where)
            numbers = _items(entry, where) if operator in ("in", "nin") else [entry]
            if not numbers:
                raise Blocked(where, "does not name any value")
            values: list[str] = []
            for number in numbers:
                found = self._references.estimates(_number(number, where))
                if found is None:
                    raise Blocked(where, "names an estimate that is not on an imported team's scale")
                values.extend(found)
            if operator == "neq":
                values.append(UNSET)
            parts.append(_leaf("estimate", values, excluded=operator in EXCLUSIONS))
        return _all(parts)

    def _due_date(self, value: Any, path: str) -> Condition:
        """The due date against fixed days. A relative one moves with Linear's own clock, so it blocks."""
        after: list[date] = []
        before: list[date] = []
        for operator, entry in _fields(value, path).items():
            where = _at(path, operator)
            if operator not in ("eq", "lt", "lte", "gt", "gte"):
                raise _unsupported(where)
            day = _day(entry, where) if isinstance(entry, str) and DAY.match(entry) else None
            if day is None:
                raise Blocked(where, "is not a fixed day")
            if operator in ("gt", "gte", "eq"):
                after.append(day if operator == "gt" else _shifted(day, -1, where))
            if operator in ("lt", "lte", "eq"):
                before.append(day if operator == "lt" else _shifted(day, 1, where))
        return _between("due", after, before)

    def _created_at(self, value: Any, path: str) -> Condition:
        """The creation time from or until the start of a UTC day, the only bounds a day filter can hold."""
        after: list[date] = []
        before: list[date] = []
        for operator, entry in _fields(value, path).items():
            where = _at(path, operator)
            if operator not in ("gte", "lt"):
                raise _unsupported(where)
            start = MIDNIGHT.match(entry) if isinstance(entry, str) else None
            if start is None:
                raise Blocked(where, "is not the start of a fixed UTC day")
            day = _day(start.group(1), where)
            if operator == "gte":
                after.append(_shifted(day, -1, where))
            else:
                before.append(day)
        return _between("created", after, before)


def _day(text: str, path: str) -> date:
    """One `YYYY-MM-DD` day, blocking a date that does not exist."""
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise Blocked(path, "is not a day") from None


def _shifted(day: date, days: int, path: str) -> date:
    """A day moved by a few, blocking one past the calendar's ends."""
    try:
        return day + timedelta(days=days)
    except OverflowError:
        raise Blocked(path, "is not a day Standupless can compare") from None


def _between(family: str, after: list[date], before: list[date]) -> Leaf:
    """A date condition between the latest lower and the earliest upper bound, both exclusive."""
    entries: StoredFilter = {}
    if after:
        entries[f"{family}_after"] = max(after).isoformat()
    if before:
        entries[f"{family}_before"] = min(before).isoformat()
    return Leaf(family, entries)


def _label_count(value: Any, path: str) -> Leaf:
    """Whether an issue has any label, the one count Standupless filters on."""
    fields = _fields(value, path)
    for operator, entry in fields.items():
        if len(fields) > 1 or operator not in ("eq", "neq", "gt") or _number(entry, path) != 0:
            raise _unsupported(_at(path, operator))
    return _leaf("label_id", [UNSET], excluded="eq" not in fields)


def _state_field(name: str, wanted: frozenset[str], excluded: bool) -> Callable[[ViewState], bool]:
    """A test that one field of a state is, or is not, among some values."""

    def test(state: ViewState) -> bool:
        """Whether the state's field passes."""
        held = {"id": state.linear_id, "name": state.name, "type": state.type}[name]
        return (held in wanted) != excluded

    return test


def _all_of(tests: list[Callable[[ViewState], bool]]) -> Callable[[ViewState], bool]:
    """A test that passes when every one of several does."""
    return lambda state: all(test(state) for test in tests)


def _any_of(tests: list[Callable[[ViewState], bool]]) -> Callable[[ViewState], bool]:
    """A test that passes when one of several does."""
    return lambda state: any(test(state) for test in tests)
