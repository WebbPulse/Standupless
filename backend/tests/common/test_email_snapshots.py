"""Snapshot tests for every email Standupless sends, in HTML and plain text.

Each template is rendered with fixed inputs against a fixed frontend origin and
compared byte for byte with the files in `email_snapshots/`. A deliberate change
to a template or to the shared shell is accepted by rerunning with
`UPDATE_EMAIL_SNAPSHOTS=1` and reviewing the diff. The same renders are what the
preview HTML files are made from, so what a reviewer sees is what is mailed.
"""

from __future__ import annotations

import functools
import os
import pathlib
import re
from collections.abc import Callable, Iterator
from datetime import datetime, timezone
from html import unescape as html_unescape

import pytest
from webbpulse.email_layout import ListItem
from webbpulse.identity import IdentitySettings
from webbpulse.identity.email import (
    EmailMessage,
    render_password_changed,
    render_password_reset,
    render_registration_notice,
    render_verification,
)

from app.common.core.config import settings
from app.common.db.dynamo.notify_digests import DigestEntry
from app.common.email.brand import BRAND_ACCENT, BRAND_ACCENT_DARK, EMAIL_THEME, logo_url
from app.common.email.content_report import ReportedContent, Reporter, render_content_report
from app.common.email.invite import render_invite
from app.common.standup import StandupDigest, StandupItem, StandupPerson, StandupProjectUpdate
from app.domains.identity.email import render_account_deletion
from app.domains.identity.package_glue import build_identity_settings
from app.domains.views.email import (
    pulse_line,
    render_digest,
    render_notification,
    render_project_update_due_notification,
    render_project_update_notification,
    render_pulse_digest,
    render_standup_digest,
)
from app.domains.workspaces.email import render_workspace_deletion

SNAPSHOTS = pathlib.Path(__file__).parent / "email_snapshots"
ORIGIN = "https://standupless.example"
TO = "member@example.com"
WHEN = datetime(2026, 10, 7, 9, 30, tzinfo=timezone.utc)
IDENTITY_ENVIRONMENT = {
    "IDENTITY_ISSUER": "http://api.test",
    "IDENTITY_AUDIENCE": "standupless",
    "IDENTITY_ENVIRONMENT": "test",
    "IDENTITY_SIGNER": "local",
    "IDENTITY_SIGNING_KEY_ARNS": '["arn:aws:kms:us-west-2:000000000000:key/test-signing-key"]',
}
"""The minimum the identity function's settings need to build outside Lambda."""
NOTIFICATION_KINDS = ("assigned", "commented", "mentioned", "mentioned_in_description", "status_changed")


def _entry(index: int, **fields: object) -> DigestEntry:
    """One digest entry with stable ids and times."""
    values: dict[str, object] = {
        "workspace_id": "w1",
        "recipient_id": "u1",
        "notification_id": f"n{index:02d}",
        "kind": "commented",
        "team_id": "t1",
        "actor_name": "Ada Lovelace",
        "issue_id": "i1",
        "issue_key": "ENG-12",
        "issue_title": "Fix the login redirect",
        "created_at": WHEN.replace(minute=index),
    }
    values.update(fields)
    return DigestEntry.model_validate(values)


def _item(number: int, title: str, *, count: int = 0, due_date: str | None = None) -> StandupItem:
    """One standup line with a stable id."""
    return StandupItem(
        issue_id=f"i{number}", key=f"ENG-{number}", title=title, status_id="s1", count=count, due_date=due_date
    )


def _standup() -> StandupDigest:
    """A fixed standup digest with one busy person, one with a note and one with nothing."""
    return StandupDigest(
        team_id="t1",
        team_key="ENG",
        team_name="Engineering",
        date="2026-10-06",
        cadence="daily",
        timezone="America/New_York",
        send_time="09:00",
        window_start=datetime(2026, 10, 5, 13, 0, tzinfo=timezone.utc),
        window_end=datetime(2026, 10, 6, 13, 0, tzinfo=timezone.utc),
        generated_at=datetime(2026, 10, 6, 13, 0, tzinfo=timezone.utc),
        people=[
            StandupPerson(
                user_id="u1",
                display_name="Ada Lovelace",
                completed=[_item(12, "Fix the login redirect")],
                started=[_item(14, "Speed up search")],
                commented=[_item(15, "Flaky import test", count=3)],
                blocked=[_item(16, "Rotate the signing key")],
                overdue=[_item(17, "Write the runbook", due_date="2026-10-03")],
                due_soon=[_item(18, "Ship the exporter", due_date="2026-10-08")],
                project_updates=[
                    StandupProjectUpdate(
                        update_id="pu1",
                        project_id="p1",
                        project_name="Launch",
                        health="on_track",
                        body="On track.",
                        created_at=datetime(2026, 10, 6, 10, 0, tzinfo=timezone.utc),
                    )
                ],
            ),
            StandupPerson(user_id="u2", display_name="Grace Hopper", note="Pairing on billing all day."),
            StandupPerson(user_id="u3", display_name="Mo Member"),
        ],
    )


def _identity_settings() -> IdentitySettings:
    """The product's identity settings, pinned to the snapshot origin."""
    return build_identity_settings(settings).model_copy(
        update={
            "product_name": "Standupless",
            "frontend_base_url": ORIGIN,
            "logo_url": f"{ORIGIN}/email-logo.png",
            "support_email": "support@standupless.example",
        }
    )


def _pulse_lines() -> list[ListItem]:
    """One Pulse digest's lines: an update, a health change and a completed milestone."""
    common = {"actor_name": "Ada Lovelace", "project_name": "Launch", "initiative_name": "Expand to Europe"}
    return [
        pulse_line(event_type="project_update", milestone_name="", health="at_risk", body="Slipping a week.", **common),
        pulse_line(event_type="initiative_health", milestone_name="", health="on_track", body="", **common),
        pulse_line(event_type="milestone_completed", milestone_name="Beta", health="", body="", **common),
    ]


def _cases() -> dict[str, Callable[[], EmailMessage]]:
    """Every template, by snapshot name."""
    link = f"{ORIGIN}/auth/link?token=abc123"
    cases: dict[str, Callable[[], EmailMessage]] = {
        "identity_verification": lambda: render_verification(_identity_settings(), to=TO, link=link, expiry="24 hours"),
        "identity_password_reset": lambda: render_password_reset(
            _identity_settings(), to=TO, link=link, expiry="1 hour"
        ),
        "identity_registration_notice": lambda: render_registration_notice(_identity_settings(), to=TO, link=link),
        "identity_password_changed": lambda: render_password_changed(_identity_settings(), to=TO, link=link),
        "workspace_invite": lambda: render_invite(
            to=TO,
            token="tok_123",
            workspace_name="Acme",
            role="member",
            inviter_name="Olive Owner",
            expires_at=WHEN,
        ),
        "workspace_deletion_scheduled": lambda: render_workspace_deletion(
            to=TO, workspace_name="Acme", slug="acme", actor_name="Olive Owner", purge_after=WHEN
        ),
        "workspace_deletion_cancelled": lambda: render_workspace_deletion(
            to=TO, workspace_name="Acme", slug="acme", actor_name="Olive Owner", purge_after=None, cancelled=True
        ),
        "content_report": lambda: render_content_report(
            to=TO,
            reporter=Reporter(user_id="u1", name="Mel Member", email="mel@example.com"),
            target=ReportedContent(
                kind="comment",
                url=f"{ORIGIN}/w/acme/issues/ENG-12#comment-c1",
                author_id="u2",
                workspace_id="w1",
                workspace_name="Acme",
                target_id="c1",
                text="Nobody wants you here.\nLeave, @u3.",
            ),
            reason="This comment insults a colleague.",
        ),
        "account_deleted": lambda: render_account_deletion(to=TO, workspaces_deleted=["Side project"]),
        "notification_project_update": lambda: render_project_update_notification(
            to=TO,
            actor_name="Ada Lovelace",
            project_id="p1",
            project_name="Launch",
            health="at_risk",
            workspace_slug="acme",
            body="Payments slipped a week.",
        ),
        "notification_project_update_due": lambda: render_project_update_due_notification(
            to=TO, project_id="p1", project_name="Launch", workspace_slug="acme"
        ),
        "notification_digest": lambda: render_digest(
            [
                _entry(1),
                _entry(2, kind="assigned", excerpt=""),
                _entry(3, issue_id="i2", issue_key="ENG-14", issue_title="Speed up search", excerpt="Indexed it."),
                _entry(4, kind="project_update", project_id="p1", project_name="Launch", health="on_track"),
                _entry(5, kind="project_update_due", project_id="p2", project_name="Billing"),
            ],
            to=TO,
            workspace_slug="acme",
        ),
        "notification_standup_digest": lambda: render_standup_digest(_standup(), to=TO, workspace_slug="acme"),
        "notification_pulse_digest": lambda: render_pulse_digest(
            _pulse_lines(),
            total=3,
            cadence="daily",
            to=TO,
            workspace_name="Acme",
            workspace_slug="acme",
        ),
        "notification_digest_workspace_accent": lambda: render_digest(
            [_entry(1), _entry(2, kind="assigned", excerpt="")],
            to=TO,
            workspace_slug="acme",
            accent="#3b82f6",
        ),
    }
    for kind in NOTIFICATION_KINDS:
        cases[f"notification_{kind}"] = functools.partial(
            render_notification,
            kind=kind,
            to=TO,
            actor_name="Ada Lovelace",
            issue_key="ENG-12",
            issue_title="Fix the login redirect",
            workspace_slug="acme",
            comment_excerpt="" if kind in {"assigned", "status_changed"} else "The redirect drops the next parameter.",
        )
    return cases


@pytest.fixture(autouse=True)
def _fixed_origin(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Pin the frontend origin, so the snapshots do not depend on the environment."""
    monkeypatch.setattr(settings, "FRONTEND_URL", ORIGIN)
    for key, value in IDENTITY_ENVIRONMENT.items():
        monkeypatch.setenv(key, value)
    yield


@pytest.mark.parametrize("name", sorted(_cases()))
@pytest.mark.parametrize("part", ["html", "txt"])
def test_email_matches_its_snapshot(name: str, part: str) -> None:
    """Each template renders exactly its reviewed snapshot."""
    message = _cases()[name]()
    rendered = message.html if part == "html" else message.text
    path = SNAPSHOTS / f"{name}.{part}"
    if os.environ.get("UPDATE_EMAIL_SNAPSHOTS") == "1":
        path.write_text(rendered, encoding="utf-8")
    assert path.exists(), f"No snapshot at {path}; rerun with UPDATE_EMAIL_SNAPSHOTS=1."
    assert rendered == path.read_text(encoding="utf-8")


@pytest.mark.parametrize("name", sorted(_cases()))
def test_every_email_is_branded_and_follows_house_style(name: str) -> None:
    """The logo is the hosted PNG, the copy has no em dash and never says developer."""
    message = _cases()[name]()
    assert f'src="{ORIGIN}/email-logo.png"' in message.html
    for part in (message.subject, message.text, message.html):
        assert "—" not in part
        assert "developer" not in part.lower()


def test_brand_orange_is_the_default_and_a_workspace_accent_replaces_it() -> None:
    """Product emails use the dark brand orange unless a workspace accent is passed."""
    assert f'bgcolor="{BRAND_ACCENT_DARK}"' in _cases()["notification_digest"]().html
    themed = _cases()["notification_digest_workspace_accent"]().html
    assert 'bgcolor="#3b82f6"' in themed
    assert f'bgcolor="{BRAND_ACCENT_DARK}"' not in themed


def test_an_unusable_workspace_accent_falls_back_to_brand_orange() -> None:
    """A stored colour that is not a colour still mails, in the brand orange."""
    message = render_digest([_entry(1), _entry(2)], to=TO, workspace_slug="acme", accent="orange")
    assert f'bgcolor="{BRAND_ACCENT_DARK}"' in message.html


@pytest.mark.parametrize("name", sorted(_cases()))
def test_every_email_is_dark_first_and_keeps_a_plain_text_part(name: str) -> None:
    """Every email, the identity ones included, is dark in every client, pinned against inversion, with text."""
    message = _cases()[name]()
    page, card = EMAIL_THEME.dark.page, EMAIL_THEME.dark.card
    html = message.html

    assert '<meta name="color-scheme" content="dark light">' in html
    assert '<meta name="supported-color-schemes" content="dark light">' in html
    body = re.search(r"<body ([^>]*)>", html)
    assert body is not None
    assert "wp-bg" in body.group(1)
    assert f'bgcolor="{page}"' in body.group(1)
    assert f"background-color:{page};" in body.group(1)
    assert re.search(rf'class="wp-bg" bgcolor="{page}" style="background-color:{page};', html)
    assert f'bgcolor="{card}" style="background-color:{card};' in html
    assert "@media (prefers-color-scheme:dark)" in html
    assert f"[data-ogsc] .wp-text{{color:{EMAIL_THEME.dark.text} !important;}}" in html
    assert f"[data-ogsb] .wp-bg{{background-color:{page} !important;}}" in html
    assert "u + .body .wp-gmail-keep{mix-blend-mode:difference;}" in html
    assert 'class="wp-link wp-gmail-keep"' in html
    assert 'class="wp-link"' not in html
    for light in (EMAIL_THEME.light.page, EMAIL_THEME.light.card, EMAIL_THEME.light.muted, BRAND_ACCENT):
        assert light not in html
    assert message.text.strip()
    assert "<table" not in message.text


BUTTON = re.compile(r'<td class="wp-button" align="center" bgcolor="(#[0-9a-f]{6})" style="([^"]*)"><a ([^>]*)>')
"""One rendered call to action: its fill colour, the cell's style and the link's attributes."""


@pytest.mark.parametrize("name", sorted(_cases()))
def test_every_call_to_action_is_a_bulletproof_button(name: str) -> None:
    """A button is a cell filled by `bgcolor` and inline style around a padded link, and its URL is in the text."""
    message = _cases()[name]()
    for match in BUTTON.finditer(message.html):
        color, style, anchor = match.groups()
        assert f"background-color:{color};" in style
        assert 'href="https://' in anchor
        assert "display:inline-block;padding:12px 22px;" in anchor
        href = re.search(r'href="([^"]+)"', anchor)
        assert href is not None
        assert html_unescape(href.group(1)) in message.text


def test_the_identity_emails_carry_the_product_logo_and_accent() -> None:
    """The package's own emails are configured with the same logo and brand orange."""
    identity = build_identity_settings(settings)
    assert identity.logo_url == logo_url()
    assert identity.email_accent_color == BRAND_ACCENT
    assert logo_url() == f"{ORIGIN}/email-logo.png"
