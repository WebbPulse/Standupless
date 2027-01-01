"""The plan limit table and its pure checks: `limit_for`, `check_limit`, storage and guests.

How each resource is counted and held to these numbers lives with the counters,
in `test_plan_usage`.
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from fastapi import HTTPException

from app.common.core.config import settings
from app.common.db.dynamo.workspaces import Workspace
from app.common.plan_limits import (
    FREE_MEMBERS,
    FREE_TEAMS,
    PLAN_GUESTS_PER_SEAT,
    PLAN_LIMIT_REACHED,
    PLAN_LIMITS,
    PLAN_STORAGE_BYTES,
    PREVIEW_FREE_GUESTS_PER_SEAT,
    PREVIEW_FREE_LIMITS,
    PREVIEW_FREE_STORAGE_BYTES,
    PRO_ERA_FREE_LIMITS,
    LimitedResource,
    check_guests,
    check_limit,
    check_storage,
    guest_allowance,
    guests_per_seat_of,
    issue_limit_of,
    limit_for,
    monthly_download_bytes_of,
    monthly_requests_of,
    storage_limit_of,
)


def test_every_plan_caps_every_resource() -> None:
    """Every plan has a number for every limited resource, so no create route reads a gap."""
    assert set(PLAN_LIMITS) == {"free", "standard", "pro", "business"}
    for limits in (*PLAN_LIMITS.values(), PREVIEW_FREE_LIMITS, PRO_ERA_FREE_LIMITS):
        assert set(limits) == set(LimitedResource)
    assert set(PLAN_STORAGE_BYTES) == set(PLAN_LIMITS) == set(PLAN_GUESTS_PER_SEAT)


def test_each_tier_is_at_least_as_generous_as_the_one_below() -> None:
    """Upgrading never lowers a ceiling."""
    for lower_plan, higher_plan in (("free", "standard"), ("standard", "business"), ("free", "pro")):
        for resource in LimitedResource:
            assert PLAN_LIMITS[lower_plan][resource] <= PLAN_LIMITS[higher_plan][resource]
        assert PLAN_STORAGE_BYTES[lower_plan] <= PLAN_STORAGE_BYTES[higher_plan]
        assert PLAN_GUESTS_PER_SEAT[lower_plan] <= PLAN_GUESTS_PER_SEAT[higher_plan]


def test_free_keeps_its_preview_limits_until_billing_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """With no way to upgrade the free plan stays generous; billing turns on the launch numbers."""
    assert limit_for("free", LimitedResource.TEAMS) == PREVIEW_FREE_LIMITS[LimitedResource.TEAMS]

    monkeypatch.setattr(settings, "BILLING_ENABLED", True)

    assert limit_for("free", LimitedResource.TEAMS) == FREE_TEAMS
    assert limit_for("free", LimitedResource.MEMBERS) == FREE_MEMBERS


def test_paid_plans_read_their_own_limits_either_way(monkeypatch: pytest.MonkeyPatch) -> None:
    """A paid workspace is never held to the preview numbers."""
    for enabled in (False, True):
        monkeypatch.setattr(settings, "BILLING_ENABLED", enabled)
        workspace = Workspace(name="Acme", slug="acme", plan="standard")
        assert limit_for(workspace, LimitedResource.WEBHOOKS) == PLAN_LIMITS["standard"][LimitedResource.WEBHOOKS]


def test_under_the_limit_passes() -> None:
    """A count below the limit is allowed through without a word."""
    check_limit("free", LimitedResource.TEAMS, limit_for("free", LimitedResource.TEAMS) - 1)


def test_at_the_limit_is_a_403_with_a_stable_code() -> None:
    """Reaching the limit refuses with the code, resource and number a client renders."""
    limit = limit_for("free", LimitedResource.WEBHOOKS)
    with pytest.raises(HTTPException) as caught:
        check_limit(Workspace(name="Acme", slug="acme"), LimitedResource.WEBHOOKS, limit)

    assert caught.value.status_code == 403
    detail = cast(dict[str, Any], caught.value.detail)
    assert detail["error_code"] == PLAN_LIMIT_REACHED
    assert detail["details"] == {"resource": "webhooks", "limit": limit, "plan": "free"}
    assert f"{limit} webhooks" in detail["message"]
    assert "\u2014" not in detail["message"]


def test_an_unknown_or_missing_plan_reads_as_free() -> None:
    """A plan name the table does not hold narrows to free rather than lifting the cap."""
    free = limit_for("free", LimitedResource.MEMBERS)
    assert limit_for("enterprise", LimitedResource.MEMBERS) == free
    assert limit_for(None, LimitedResource.MEMBERS) == free


def test_storage_and_guests_keep_preview_numbers_until_billing_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Free is generous on storage and guests until an upgrade exists, then reads its launch numbers."""
    assert storage_limit_of("free") == PREVIEW_FREE_STORAGE_BYTES
    assert guests_per_seat_of("free") == PREVIEW_FREE_GUESTS_PER_SEAT

    monkeypatch.setattr(settings, "BILLING_ENABLED", True)

    assert storage_limit_of("free") == PLAN_STORAGE_BYTES["free"]
    assert guests_per_seat_of("free") == PLAN_GUESTS_PER_SEAT["free"]
    assert storage_limit_of("business") == PLAN_STORAGE_BYTES["business"]


def test_an_upload_past_the_pooled_storage_is_refused() -> None:
    """Storage refuses the upload that would cross the limit, not the one that lands on it."""
    limit = storage_limit_of("free")
    check_storage("free", limit - 10, 10)

    with pytest.raises(HTTPException) as caught:
        check_storage("free", limit - 10, 11)

    detail = cast(dict[str, Any], caught.value.detail)
    assert caught.value.status_code == 403
    assert detail["error_code"] == PLAN_LIMIT_REACHED
    assert detail["details"] == {"resource": "storage", "limit": limit, "plan": "free"}
    assert "GiB" in detail["message"]
    assert "\u2014" not in detail["message"]


def test_the_guest_allowance_scales_with_seats() -> None:
    """Each seat earns its plan's guests, and an empty workspace still counts one seat."""
    per_seat = guests_per_seat_of("standard")
    assert guest_allowance("standard", 3) == 3 * per_seat
    assert guest_allowance("standard", 0) == per_seat

    check_guests("standard", 2 * per_seat - 1, 2)
    with pytest.raises(HTTPException) as caught:
        check_guests("standard", 2 * per_seat, 2)
    detail = cast(dict[str, Any], caught.value.detail)
    assert detail["details"] == {"resource": "guests", "limit": 2 * per_seat, "plan": "standard"}


def test_free_admits_no_guests_once_billing_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """With billing on the free plan includes no guests at all, and says so."""
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)

    with pytest.raises(HTTPException) as caught:
        check_guests("free", 0, 5)

    detail = cast(dict[str, Any], caught.value.detail)
    assert detail["details"]["limit"] == 0
    assert "does not include guests" in detail["message"]


@pytest.fixture
def pro_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Billing on with Pro as the plan on sale."""
    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)


def test_free_drops_to_its_smaller_limits_only_while_pro_is_on_sale(monkeypatch: pytest.MonkeyPatch) -> None:
    """The Pro switch alone changes nothing; with billing on too, Free reads the new ceilings."""
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)
    assert limit_for("free", LimitedResource.MEMBERS) == PREVIEW_FREE_LIMITS[LimitedResource.MEMBERS]
    assert issue_limit_of("free") is None
    assert monthly_requests_of("free") is None

    monkeypatch.setattr(settings, "BILLING_ENABLED", True)

    assert limit_for("free", LimitedResource.MEMBERS) == 3
    assert limit_for("free", LimitedResource.TEAMS) == 1
    assert limit_for("free", LimitedResource.AGENTS) == 1
    assert storage_limit_of("free") == 500 * 1024**2
    assert issue_limit_of("free") == 500
    assert monthly_requests_of("free") == 50_000


def test_a_comp_does_not_keep_the_seats_of_an_ended_subscription(pro_on: None) -> None:
    """A Pro comp pools over one seat once the subscription it sat beside is no longer paid."""
    ended = Workspace(name="Acme", slug="acme", plan="free", subscription_status="canceled", billed_seats=40)
    ended.comp_plan = "pro"
    assert monthly_requests_of(ended) == 100_000
    assert storage_limit_of(ended) == 25 * 1024**3


def test_downloads_are_capped_only_while_pro_is_on_sale(monkeypatch: pytest.MonkeyPatch) -> None:
    """Free gets 1 GiB a month and Pro 25 GiB a paid seat, and the older paid plans no cap."""
    four = Workspace(name="Acme", slug="acme", plan="pro", billed_seats=4)
    assert monthly_download_bytes_of("free") is None
    assert monthly_download_bytes_of(four) is None

    monkeypatch.setattr(settings, "BILLING_ENABLED", True)
    monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", True)

    assert monthly_download_bytes_of("free") == 1024**3
    assert monthly_download_bytes_of(four) == 100 * 1024**3
    assert monthly_download_bytes_of("standard") is None
    assert monthly_download_bytes_of("business") is None


def test_nobody_is_capped_on_requests_while_pro_is_off_sale() -> None:
    """A workspace already on Pro has no monthly cap with the switch off."""
    assert monthly_requests_of(Workspace(name="Acme", slug="acme", plan="pro", billed_seats=2)) is None


def test_pro_pools_storage_and_requests_over_its_paid_seats(pro_on: None) -> None:
    """Ten paid seats earn ten times the storage and requests, and an unknown count earns one seat's."""
    ten = Workspace(name="Acme", slug="acme", plan="pro", billed_seats=10)
    unknown = Workspace(name="Acme", slug="acme", plan="pro")

    assert storage_limit_of(ten) == 250 * 1024**3
    assert monthly_requests_of(ten) == 1_000_000
    assert storage_limit_of(unknown) == 25 * 1024**3
    assert monthly_requests_of(unknown) == 100_000
    assert issue_limit_of(ten) is None


@pytest.mark.parametrize("plan", ["standard", "business"])
def test_an_older_paid_plan_keeps_every_limit_while_pro_is_on_sale(plan: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Paid or comped, Standard and Business read the same numbers with the switch off and on."""
    paid = Workspace(name="Acme", slug="acme", plan=plan, billed_seats=40)
    comped = Workspace(name="Acme", slug="acme", comp_plan=plan)
    for enabled in (False, True):
        monkeypatch.setattr(settings, "BILLING_ENABLED", True)
        monkeypatch.setattr(settings, "BILLING_PRO_ENABLED", enabled)
        for workspace in (paid, comped):
            for resource in LimitedResource:
                assert limit_for(workspace, resource) == PLAN_LIMITS[plan][resource]
            assert storage_limit_of(workspace) == PLAN_STORAGE_BYTES[plan]
            assert issue_limit_of(workspace) is None
            assert monthly_requests_of(workspace) is None


def test_a_business_comp_outranks_a_pro_subscription() -> None:
    """Buying Pro never lowers a workspace that is comped to Business."""
    workspace = Workspace(name="Acme", slug="acme", plan="pro", comp_plan="business")
    assert workspace.effective_plan() == "business"


def test_small_limits_read_naturally_in_a_refusal(pro_on: None) -> None:
    """A limit of one is singular, and storage below a GiB is not reported as zero."""
    with pytest.raises(HTTPException) as teams:
        check_limit("free", LimitedResource.TEAMS, 2)
    with pytest.raises(HTTPException) as storage:
        check_storage("free", storage_limit_of("free"), 1)

    assert "limit of 1 team." in cast(dict[str, Any], teams.value.detail)["message"]
    assert "limit of 500 MiB of storage" in cast(dict[str, Any], storage.value.detail)["message"]
