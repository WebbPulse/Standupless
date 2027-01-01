"""The shared issue filter, held directly rather than through a route.

The list route and the MCP search tool both run this one filter, so its rules are
pinned here once: values in a field are ORed, fields are ANDed, `none` matches the
unset field, `me` is the caller, and a `_not` field excludes.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timezone
from typing import Any

import pytest

from app.common.customer_index import CustomerIndex, CustomerProfile
from app.common.db.dynamo.issues import Issue
from app.common.issue_filters import InvalidFilterValue, IssueFilter, UnknownStatusCategory, build_issue_filter

CALLER = "01JB0000000000000000CALLER"


def _issue(**fields: Any) -> Issue:
    """One in-memory issue with only the fields a test cares about set."""
    base: dict[str, Any] = {
        "workspace_id": "ws",
        "team_id": "team",
        "key": "ABC-1",
        "number": 1,
        "title": "An issue",
        "status_id": "todo",
        "created_by": CALLER,
    }
    base.update(fields)
    return Issue(**base)


def test_an_empty_filter_matches_everything() -> None:
    """No filter is no narrowing, including for an issue with every field unset."""
    assert IssueFilter().matches(_issue())


def test_values_within_a_field_are_ored() -> None:
    """Repeated values are any-of, which is what `k=a&k=b` means to every client."""
    wanted = build_issue_filter(user_id=CALLER, status_id=["todo", "doing"])

    assert wanted.matches(_issue(status_id="todo"))
    assert wanted.matches(_issue(status_id="doing"))
    assert not wanted.matches(_issue(status_id="done"))


def test_fields_are_anded() -> None:
    """Two fields both have to hold."""
    wanted = build_issue_filter(user_id=CALLER, status_id="todo", priority="urgent")

    assert wanted.matches(_issue(status_id="todo", priority="urgent"))
    assert not wanted.matches(_issue(status_id="todo", priority="low"))


def test_a_scalar_value_reads_as_a_one_item_list() -> None:
    """A saved view holding a string expands the same as one holding a list."""
    assert build_issue_filter(user_id=CALLER, status_id="todo") == build_issue_filter(
        user_id=CALLER, status_id=["todo"]
    )


@pytest.mark.parametrize("field", ["assignee_id", "project_id", "cycle_id", "parent_id"])
def test_none_matches_the_unset_field(field: str) -> None:
    """`none` is unassigned, no project, no cycle or top level."""
    wanted = build_issue_filter(user_id=CALLER, **{field: "none"})

    assert wanted.matches(_issue())
    assert not wanted.matches(_issue(**{field: "x"}))


def test_none_combines_with_ids() -> None:
    """`none` is one value among the others, so "mine or unassigned" is one filter."""
    wanted = build_issue_filter(user_id=CALLER, assignee_id=["me", "none"])

    assert wanted.matches(_issue(assignee_id=CALLER))
    assert wanted.matches(_issue())
    assert not wanted.matches(_issue(assignee_id="someone"))


def test_priority_none_is_the_literal_priority() -> None:
    """Priority is never unset, so `none` there is the stored value `none`."""
    wanted = build_issue_filter(user_id=CALLER, priority="none")

    assert wanted.matches(_issue(priority="none"))
    assert not wanted.matches(_issue(priority="high"))


def test_labels_are_any_of_and_none_means_unlabelled() -> None:
    """A label filter matches an issue carrying any one of the labels."""
    wanted = build_issue_filter(user_id=CALLER, label_id=["bug", "none"])

    assert wanted.matches(_issue(label_ids=["bug", "ui"]))
    assert wanted.matches(_issue(label_ids=[]))
    assert not wanted.matches(_issue(label_ids=["ui"]))


def test_negations_exclude() -> None:
    """A `_not` field drops any issue matching one of its values."""
    wanted = build_issue_filter(user_id=CALLER, status_id_not=["done"], label_id_not=["wontfix"])

    assert wanted.matches(_issue(status_id="todo", label_ids=["bug"]))
    assert not wanted.matches(_issue(status_id="done"))
    assert not wanted.matches(_issue(label_ids=["bug", "wontfix"]))


def test_label_not_none_means_labelled() -> None:
    """Excluding `none` from labels keeps only issues that carry one."""
    wanted = build_issue_filter(user_id=CALLER, label_id_not="none")

    assert wanted.matches(_issue(label_ids=["bug"]))
    assert not wanted.matches(_issue(label_ids=[]))


def test_status_category_reads_the_category_map() -> None:
    """A category filter is judged through the status's category, and the US spelling is accepted."""
    wanted = build_issue_filter(user_id=CALLER, status_category=["started", "canceled"])
    categories = {"todo": "unstarted", "doing": "started", "dropped": "cancelled"}

    assert wanted.needs_categories
    assert wanted.matches(_issue(status_id="doing"), categories)
    assert wanted.matches(_issue(status_id="dropped"), categories)
    assert not wanted.matches(_issue(status_id="todo"), categories)
    assert not wanted.matches(_issue(status_id="unknown"), categories)


def test_an_unknown_category_is_refused() -> None:
    """A misspelt category raises rather than matching nothing."""
    with pytest.raises(UnknownStatusCategory):
        build_issue_filter(user_id=CALLER, status_category="finished")


def test_due_bounds_are_strict_and_need_a_date() -> None:
    """`due_before` and `due_after` exclude the bound itself and undated issues."""
    wanted = build_issue_filter(user_id=CALLER, due_after="2026-01-01", due_before="2026-02-01")

    assert wanted.matches(_issue(due_date="2026-01-15"))
    assert not wanted.matches(_issue(due_date="2026-02-01"))
    assert not wanted.matches(_issue())


def test_the_fingerprint_moves_with_the_filter_and_ignores_value_order() -> None:
    """A cursor is bound to the filter, but not to how its values were ordered."""
    first = build_issue_filter(user_id=CALLER, status_id=["a", "b"])
    same = build_issue_filter(user_id=CALLER, status_id=["b", "a"])
    other = build_issue_filter(user_id=CALLER, status_id=["a"])

    assert first.fingerprint() == same.fingerprint()
    assert first.fingerprint() != other.fingerprint()


def test_creator_me_is_the_caller_and_its_negation_excludes() -> None:
    """Created by me keeps the caller's issues, and the negated form drops them."""
    mine = _issue(created_by=CALLER)
    theirs = _issue(created_by="01JB00000000000000000OTHER")

    wanted = build_issue_filter(user_id=CALLER, creator_id="me")
    excluded = build_issue_filter(user_id=CALLER, creator_id_not="me")

    assert wanted.matches(mine) and not wanted.matches(theirs)
    assert excluded.matches(theirs) and not excluded.matches(mine)


def test_an_archived_issue_is_hidden_unless_asked_for() -> None:
    """Lists and boards leave archived issues out, and the flag brings them back."""
    archived = _issue(archived_at=datetime(2026, 9, 1, tzinfo=timezone.utc))

    assert not IssueFilter().matches(archived)
    assert IssueFilter().matches(_issue())
    assert build_issue_filter(user_id=CALLER, include_archived=True).matches(archived)


def test_the_fingerprint_moves_with_include_archived() -> None:
    """A cursor cut without archived issues is not reused for a list that has them."""
    hidden = build_issue_filter(user_id=CALLER)
    shown = build_issue_filter(user_id=CALLER, include_archived=True)

    assert hidden.fingerprint() != shown.fingerprint()


def test_estimate_none_matches_only_the_unestimated() -> None:
    """`none` is the issue with no estimate, and a blank estimate reads as none too."""
    wanted = build_issue_filter(user_id=CALLER, estimate="none")

    assert wanted.matches(_issue())
    assert wanted.matches(_issue(estimate=" "))
    assert not wanted.matches(_issue(estimate="M"))
    assert not wanted.matches(_issue(estimate="0"))


def test_estimate_takes_one_value_or_several_in_any_case() -> None:
    """One estimate narrows to it, several are any-of, and `m` is `M`."""
    one = build_issue_filter(user_id=CALLER, estimate="m")
    several = build_issue_filter(user_id=CALLER, estimate=["S", "M", "none"])

    assert one.matches(_issue(estimate="M"))
    assert not one.matches(_issue(estimate="L"))
    assert not one.matches(_issue())
    assert several.matches(_issue(estimate="S"))
    assert several.matches(_issue())
    assert not several.matches(_issue(estimate="XL"))


def test_estimate_not_excludes_and_none_leaves_out_the_unestimated() -> None:
    """The negation drops the named estimates, and `none` there keeps only estimated issues."""
    no_large = build_issue_filter(user_id=CALLER, estimate_not=["L", "XL"])
    estimated = build_issue_filter(user_id=CALLER, estimate_not="none")

    assert no_large.matches(_issue(estimate="M"))
    assert no_large.matches(_issue())
    assert not no_large.matches(_issue(estimate="xl"))
    assert estimated.matches(_issue(estimate="3"))
    assert not estimated.matches(_issue())


def test_team_id_in_keeps_only_the_named_teams() -> None:
    """Several teams are any-of, so a workspace view can narrow to a few of them."""
    wanted = build_issue_filter(user_id=CALLER, team_id_in=["team", "other"])

    assert wanted.matches(_issue(team_id="team"))
    assert wanted.matches(_issue(team_id="other"))
    assert not wanted.matches(_issue(team_id="third"))


def test_team_id_not_excludes_the_named_teams() -> None:
    """The none-of form leaves every other team in."""
    wanted = build_issue_filter(user_id=CALLER, team_id_not=["team"])

    assert not wanted.matches(_issue(team_id="team"))
    assert wanted.matches(_issue(team_id="other"))


def test_created_bounds_compare_by_day_and_exclude_the_bound() -> None:
    """After and before are exclusive days, and both together are a window."""
    wanted = build_issue_filter(user_id=CALLER, created_after="2026-10-01", created_before="2026-10-05")

    assert not wanted.matches(_issue(created_at=datetime(2026, 10, 1, 23, 0, tzinfo=timezone.utc)))
    assert wanted.matches(_issue(created_at=datetime(2026, 10, 2, 0, 1, tzinfo=timezone.utc)))
    assert wanted.matches(_issue(created_at=datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)))
    assert not wanted.matches(_issue(created_at=datetime(2026, 10, 5, 0, 0, tzinfo=timezone.utc)))


def test_updated_bounds_take_a_full_timestamp_as_its_day() -> None:
    """A bound sent as a timestamp is read as its day, so a client may send either."""
    wanted = build_issue_filter(user_id=CALLER, updated_after="2026-10-01T18:30:00Z")

    assert not wanted.matches(_issue(updated_at=datetime(2026, 10, 1, 20, 0, tzinfo=timezone.utc)))
    assert wanted.matches(_issue(updated_at=datetime(2026, 10, 2, 8, 0, tzinfo=timezone.utc)))


def test_new_filters_move_the_fingerprint() -> None:
    """A cursor cut under one team or date window does not carry over to another."""
    plain = build_issue_filter(user_id=CALLER)

    assert build_issue_filter(user_id=CALLER, team_id_in="team").fingerprint() != plain.fingerprint()
    assert build_issue_filter(user_id=CALLER, created_after="2026-10-01").fingerprint() != plain.fingerprint()


def test_is_blocked_reads_the_open_blocker_count() -> None:
    """Blocked means an open blocker counts on the row, so no extra read is needed."""
    blocked = build_issue_filter(user_id=CALLER, is_blocked="true")
    unblocked = build_issue_filter(user_id=CALLER, is_blocked=False)

    assert blocked.matches(_issue(blocked_by_open_count=1))
    assert not blocked.matches(_issue())
    assert unblocked.matches(_issue())
    assert not unblocked.matches(_issue(blocked_by_open_count=2))


def test_is_blocking_reads_the_open_blocking_count() -> None:
    """Blocking means an open issue it blocks counts on the row, the marker the row shows."""
    blocking = build_issue_filter(user_id=CALLER, is_blocking="true")
    not_blocking = build_issue_filter(user_id=CALLER, is_blocking=False)

    assert not blocking.needs_relations and not blocking.needs_categories
    assert blocking.matches(_issue(blocking_count=1))
    assert not blocking.matches(_issue())
    assert not_blocking.matches(_issue())
    assert not not_blocking.matches(_issue(blocking_count=3))


def test_release_held_reads_the_hold_on_the_row() -> None:
    """Held means a release stamped the row, so no extra read is needed."""
    held = build_issue_filter(user_id=CALLER, release_held="true")
    rest = build_issue_filter(user_id=CALLER, release_held=False)
    flagged = _issue(release_held_at=datetime(2026, 12, 28, tzinfo=timezone.utc), release_held_by="acme/app#90")

    assert not held.needs_relations and not held.needs_categories
    assert held.matches(flagged)
    assert not held.matches(_issue())
    assert rest.matches(_issue())
    assert not rest.matches(flagged)


def test_has_relation_is_any_of_the_named_types() -> None:
    """Each named type is ORed, read from the resolved link index."""
    wanted = build_issue_filter(user_id=CALLER, has_relation=["relates_to", "duplicate_of"])
    resolved = IssueFilter(
        has_relations=wanted.has_relations,
        relation_ids={"relates_to": frozenset({"A"}), "blocks": frozenset({"B"})},
    )

    assert resolved.matches(_issue(issue_id="A"))
    assert not resolved.matches(_issue(issue_id="B"))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("is_blocked", "maybe"),
        ("is_blocking", ["true", "false"]),
        ("release_held", "maybe"),
        ("has_relation", "parent_of"),
    ],
)
def test_relation_filters_refuse_values_outside_their_set(field: str, value: Any) -> None:
    """A typo is refused rather than quietly matching nothing."""
    with pytest.raises(UnknownStatusCategory):
        build_issue_filter(user_id=CALLER, **{field: value})


def test_the_link_index_does_not_move_the_fingerprint() -> None:
    """A cursor stays valid while links change between pages."""
    wanted = build_issue_filter(user_id=CALLER, has_relation="blocks")

    assert wanted.fingerprint() == replace(wanted, relation_ids={"blocks": frozenset({"A"})}).fingerprint()
    assert wanted.fingerprint() != build_issue_filter(user_id=CALLER).fingerprint()


def test_the_release_filter_reads_every_release_an_issue_shipped_in() -> None:
    """An issue in two releases matches either, `none` keeps unreleased issues and `_not` drops them."""
    index = {"one": frozenset({"R1", "R2"}), "two": frozenset({"R2"})}
    one, two, three = _issue(issue_id="one"), _issue(issue_id="two"), _issue(issue_id="three")

    def kept(**values: Any) -> set[str]:
        wanted = replace(build_issue_filter(user_id=CALLER, **values), release_index=index)
        return {issue.issue_id for issue in (one, two, three) if wanted.matches(issue)}

    assert kept(release_id="R1") == {"one"}
    assert kept(release_id="R2") == {"one", "two"}
    assert kept(release_id=["R1", "none"]) == {"one", "three"}
    assert kept(release_id_not="R1") == {"two", "three"}
    assert kept(release_id_not="none") == {"one", "two"}


def test_a_release_condition_asks_for_the_release_index() -> None:
    """Only a filter naming a release, here or in a group, pays for the link read, which is not fingerprinted."""
    assert not build_issue_filter(user_id=CALLER).needs_releases
    assert build_issue_filter(user_id=CALLER, release_id="R1").needs_releases
    assert build_issue_filter(user_id=CALLER, groups=[{"release_id_not": "none"}]).needs_releases
    wanted = build_issue_filter(user_id=CALLER, release_id="R1")
    assert wanted.fingerprint() == replace(wanted, release_index={"A": frozenset({"R1"})}).fingerprint()


def _customer_index() -> CustomerIndex:
    """Three issues: A asked by an active enterprise and a trial startup, B by one churned customer, C by none."""
    return CustomerIndex(
        customers={("issue", "A"): frozenset({"big", "small"}), ("issue", "B"): frozenset({"gone"})},
        counts={("issue", "A"): 3, ("issue", "B"): 1},
        important={("issue", "A"): 1},
        profiles={
            "big": CustomerProfile(status_id="active", tier_id="enterprise", revenue=900_000, size=5000),
            "small": CustomerProfile(status_id="trial", tier_id="startup", revenue=1_000, size=4),
            "gone": CustomerProfile(status_id="churned", revenue=None, size=None),
        },
    )


def _kept(**values: Any) -> set[str]:
    """The issues among A, B and C a customer field filter keeps against the seeded index."""
    wanted = replace(build_issue_filter(user_id=CALLER, **values), customer_index=_customer_index())
    return {issue_id for issue_id in ("A", "B", "C") if wanted.matches(_issue(issue_id=issue_id))}


def test_customer_status_and_tier_read_any_asking_customer_and_none_means_unrequested() -> None:
    """Any of the asking customers holding a wanted entry keeps the issue, and `none` is no customer at all."""
    assert _kept(customer_status_id="trial") == {"A"}
    assert _kept(customer_status_id=["churned", "none"]) == {"B", "C"}
    assert _kept(customer_status_id_not="active") == {"B", "C"}
    assert _kept(customer_status_id_not="none") == {"A", "B"}
    assert _kept(customer_tier_id="enterprise") == {"A"}
    assert _kept(customer_tier_id="none") == {"C"}
    assert _kept(customer_tier_id_not="startup") == {"B", "C"}


def test_customer_revenue_and_size_bounds_are_inclusive_on_some_asking_customer() -> None:
    """One asking customer inside both bounds keeps the issue; an unset figure meets no bound."""
    assert _kept(customer_revenue_min="900000") == {"A"}
    assert _kept(customer_revenue_max=1000) == {"A"}
    assert _kept(customer_revenue_min=2000, customer_revenue_max=10_000) == set()
    assert _kept(customer_size_max="4") == {"A"}
    assert _kept(customer_size_min=0) == {"A"}


def test_customer_request_count_and_important_flag() -> None:
    """The request count counts every request, a max of 0 keeps the unrequested, important needs one flagged."""
    assert _kept(customer_request_count_min=2) == {"A"}
    assert _kept(customer_request_count_min=1, customer_request_count_max=1) == {"B"}
    assert _kept(customer_request_count_max=0) == {"C"}
    assert _kept(customer_important=True) == {"A"}
    assert _kept(customer_important="false") == {"B", "C"}


def test_customer_fields_hold_inside_groups() -> None:
    """A group of customer conditions ORs under `any`, and asks for the profiles it reads."""
    wanted = build_issue_filter(
        user_id=CALLER,
        groups=[{"match": "any", "customer_tier_id": "startup", "customer_request_count_max": "0"}],
    )

    assert wanted.needs_customers and wanted.needs_customer_profiles
    index = _customer_index()
    groups = tuple(replace(group, customer_index=index) for group in wanted.groups)
    indexed = replace(wanted, customer_index=index, groups=groups)
    assert {issue_id for issue_id in "ABC" if indexed.matches(_issue(issue_id=issue_id))} == {"A", "C"}


def test_only_field_conditions_ask_for_customer_profiles() -> None:
    """A request count or important filter reads requests alone; status, tier, revenue and size read customers."""
    counted = build_issue_filter(user_id=CALLER, customer_request_count_min=1, customer_important=True)
    assert counted.needs_customers and not counted.needs_customer_profiles
    for field in ("customer_status_id", "customer_tier_id_not", "customer_revenue_min", "customer_size_max"):
        value = "1" if field.endswith(("_min", "_max")) else "active"
        wanted = build_issue_filter(user_id=CALLER, **{field: value})
        assert wanted.needs_customers and wanted.needs_customer_profiles
    assert not IssueFilter().needs_customers


@pytest.mark.parametrize("value", [True, -1, "-1", "1.5", "lots", "\u0663", "1" * 17, 10**15 + 1, ["1", "2"]])
def test_a_customer_number_bound_refuses_anything_but_a_whole_number(value: Any) -> None:
    """A bool, negative, fraction, non-ASCII digit, oversized or repeated bound is a refusal, not no bound."""
    with pytest.raises(UnknownStatusCategory):
        build_issue_filter(user_id=CALLER, customer_revenue_min=value)


def test_customer_field_filters_move_the_fingerprint_and_the_index_does_not() -> None:
    """Each new key changes the cursor binding, the resolved index never does."""
    plain = build_issue_filter(user_id=CALLER)
    for values in (
        {"customer_status_id": "active"},
        {"customer_tier_id_not": "none"},
        {"customer_revenue_min": "5"},
        {"customer_size_max": 5},
        {"customer_request_count_max": 0},
        {"customer_important": True},
    ):
        wanted = build_issue_filter(user_id=CALLER, **values)
        assert wanted.fingerprint() != plain.fingerprint()
        assert wanted.fingerprint() == replace(wanted, customer_index=_customer_index()).fingerprint()


def test_relative_bounds_resolve_against_the_request_day(monkeypatch: pytest.MonkeyPatch) -> None:
    """`-2w` keeps the last fortnight of whatever day the list runs, so a saved view keeps rolling."""
    monkeypatch.setattr("app.common.relative_days.utc_today", lambda: date(2026, 10, 25))
    wanted = build_issue_filter(user_id=CALLER, created_after="-2w")

    assert wanted.created_after == "2026-10-11"
    assert not wanted.matches(_issue(created_at=datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)))
    assert wanted.matches(_issue(created_at=datetime(2026, 10, 12, 0, 1, tzinfo=timezone.utc)))

    monkeypatch.setattr("app.common.relative_days.utc_today", lambda: date(2026, 11, 1))
    assert build_issue_filter(user_id=CALLER, created_after="-2w").created_after == "2026-10-18"


def test_relative_due_bounds_resolve_both_ways(monkeypatch: pytest.MonkeyPatch) -> None:
    """Due within a week and overdue are both relative to the request day."""
    monkeypatch.setattr("app.common.relative_days.utc_today", lambda: date(2026, 10, 25))
    wanted = build_issue_filter(user_id=CALLER, due_before="+1w", due_after="today")

    assert wanted.due_before == "2026-11-01"
    assert wanted.due_after == "2026-10-25"
    assert wanted.matches(_issue(due_date="2026-10-31"))
    assert not wanted.matches(_issue(due_date="2026-10-25"))
    assert build_issue_filter(user_id=CALLER, completed_before="-1m").completed_before == "2026-09-25"
    assert build_issue_filter(user_id=CALLER, updated_after="-1d").updated_after == "2026-10-24"


def test_relative_bounds_resolve_inside_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    """A condition group's date bound resolves the same way as the top level's."""
    monkeypatch.setattr("app.common.relative_days.utc_today", lambda: date(2026, 10, 25))
    wanted = build_issue_filter(user_id=CALLER, groups=[{"created_after": "-7d"}])

    assert wanted.groups[0].created_after == "2026-10-18"


def test_absolute_due_bounds_are_untouched() -> None:
    """A stored absolute due bound behaves exactly as it did before relative bounds."""
    wanted = build_issue_filter(user_id=CALLER, due_before="2026-02-01T00:00:00Z")

    assert wanted.due_before == "2026-02-01T00:00:00Z"


def test_a_malformed_relative_bound_is_refused() -> None:
    """A typo in a relative bound is a 422, not a filter that silently keeps nothing."""
    with pytest.raises(InvalidFilterValue):
        build_issue_filter(user_id=CALLER, created_after="-2weeks")
    with pytest.raises(InvalidFilterValue):
        build_issue_filter(user_id=CALLER, due_before="tomorrow")
