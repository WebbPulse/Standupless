"""Slack bot tokens, GitLab access tokens and channel URLs on the shared `PurposeEnvelope`.

Each value already stored was sealed by the module's old `_cipher()` builder, so
each kind is sealed here with that exact code and opened through the module's own
reader. New values are written in the `purpose-hkdf-v1` scheme, still bound to
their row, and never open as another kind of secret.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import pytest
from webbpulse.identity.crypto import EnvelopeDecryptionFailed, SealedSecret

from app.common.db.dynamo.channels import ChannelDestination
from app.common.db.dynamo.gitlab import GitlabConnection
from app.common.db.dynamo.slack import SlackInstallation
from app.domains.integrations.channels import urls
from app.domains.integrations.gitlab import tokens as gitlab_tokens
from app.domains.integrations.slack import tokens as slack_tokens
from tests.legacy_sealing import MASTER, legacy_seal

WORKSPACE = "01JB0000000000000000000WSP"

ROW = "01JB0000000000000000000ROW"

OTHER_ROW = "01JB0000000000000000000OTH"

PLAINTEXT = "xoxb-a-secret-that-must-survive-the-move"


@pytest.fixture(autouse=True)
def master_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The master key a deployed function reads from its app secret."""
    monkeypatch.setenv("WEBHOOK_SIGNING_KEY", MASTER)


def _slack_open(fields: dict[str, str], row: str) -> str:
    """Open stored Slack token fields through `open_token`."""
    installation = SlackInstallation(
        workspace_id=WORKSPACE,
        github_key=f"slack#{row}",
        slack_team_id=row,
        token_ciphertext=fields["ciphertext"],
        token_nonce=fields["nonce"],
        token_salt=fields["salt"],
        token_scheme=fields["scheme"],
        installed_by="user",
    )
    return slack_tokens.open_token(installation)


def _slack_seal(row: str, plaintext: str) -> dict[str, str]:
    """Seal a Slack token through `sealed_fields`."""
    stored = slack_tokens.sealed_fields(WORKSPACE, row, plaintext)
    return {name.removeprefix("token_"): value for name, value in stored.items()}


def _gitlab_open(fields: dict[str, str], row: str) -> str:
    """Open stored GitLab token fields through `open_token`."""
    connection = GitlabConnection(
        workspace_id=WORKSPACE,
        github_key=f"gitlab#{row}",
        connection_id=row,
        instance_url="https://gitlab.com",
        scope_kind="group",
        scope_id="1234",
        scope_path="acme",
        token_ciphertext=fields["ciphertext"],
        token_nonce=fields["nonce"],
        token_salt=fields["salt"],
        token_scheme=fields["scheme"],
        webhook_secret_hash="digest",
        connected_by="user",
    )
    return gitlab_tokens.open_token(connection)


def _gitlab_seal(row: str, plaintext: str) -> dict[str, str]:
    """Seal a GitLab token through `sealed_fields`."""
    stored = gitlab_tokens.sealed_fields(WORKSPACE, row, plaintext)
    return {name.removeprefix("token_"): str(value) for name, value in stored.items()}


def _channel_open(fields: dict[str, str], row: str) -> str:
    """Open stored channel URL fields through `open_url`."""
    destination = ChannelDestination(
        workspace_id=WORKSPACE,
        github_key=f"channel#{row}",
        channel_id=row,
        provider="slack",
        created_by="user",
        url_ciphertext=fields["ciphertext"],
        url_nonce=fields["nonce"],
        url_salt=fields["salt"],
        url_scheme=fields["scheme"],
    )
    return urls.open_url(destination)


def _channel_seal(row: str, plaintext: str) -> dict[str, str]:
    """Seal a channel URL through `sealed_fields`."""
    stored = urls.sealed_fields(WORKSPACE, row, plaintext)
    return {name.removeprefix("url_"): value for name, value in stored.items() if name != "url_hint"}


@dataclass(frozen=True)
class Kind:
    """One kind of sealed secret: its legacy derivation and its module's reader and writer."""

    name: str
    key_info: bytes
    seal_purpose: str
    open: Callable[[dict[str, str], str], str]
    seal: Callable[[str, str], dict[str, str]]


KINDS = [
    Kind("slack", slack_tokens.KEY_INFO, slack_tokens.SEAL_PURPOSE, _slack_open, _slack_seal),
    Kind("gitlab", gitlab_tokens.KEY_INFO, gitlab_tokens.SEAL_PURPOSE, _gitlab_open, _gitlab_seal),
    Kind("channel", urls.KEY_INFO, urls.SEAL_PURPOSE, _channel_open, _channel_seal),
]


def _fields(sealed: SealedSecret) -> dict[str, str]:
    """A sealed value as the four stored fields."""
    return {"ciphertext": sealed.ciphertext, "nonce": sealed.nonce, "salt": sealed.wrapped_key, "scheme": sealed.scheme}


@pytest.mark.parametrize("kind", KINDS, ids=[kind.name for kind in KINDS])
def test_a_value_sealed_by_the_old_builder_still_opens(kind: Kind) -> None:
    sealed = legacy_seal(
        PLAINTEXT.encode(), key_info=kind.key_info, seal_purpose=kind.seal_purpose, context=f"{WORKSPACE}:{ROW}"
    )

    assert sealed.scheme == "secret-hkdf-v1"
    assert kind.open(_fields(sealed), ROW) == PLAINTEXT


@pytest.mark.parametrize("kind", KINDS, ids=[kind.name for kind in KINDS])
def test_a_value_sealed_by_the_old_builder_does_not_open_on_another_row(kind: Kind) -> None:
    sealed = legacy_seal(
        PLAINTEXT.encode(), key_info=kind.key_info, seal_purpose=kind.seal_purpose, context=f"{WORKSPACE}:{ROW}"
    )

    with pytest.raises(EnvelopeDecryptionFailed):
        kind.open(_fields(sealed), OTHER_ROW)


@pytest.mark.parametrize("kind", KINDS, ids=[kind.name for kind in KINDS])
def test_a_new_value_is_written_in_the_purpose_scheme_and_round_trips(kind: Kind) -> None:
    fields = kind.seal(ROW, PLAINTEXT)

    assert fields["scheme"] == "purpose-hkdf-v1"
    assert PLAINTEXT not in fields["ciphertext"]
    assert kind.open(fields, ROW) == PLAINTEXT
    with pytest.raises(EnvelopeDecryptionFailed):
        kind.open(fields, OTHER_ROW)


@pytest.mark.parametrize(
    ("writer", "reader"),
    [(KINDS[0], KINDS[1]), (KINDS[1], KINDS[2]), (KINDS[2], KINDS[0])],
    ids=["slack-as-gitlab", "gitlab-as-channel", "channel-as-slack"],
)
def test_a_value_never_opens_as_another_kind_of_secret(writer: Kind, reader: Kind) -> None:
    fields = writer.seal(ROW, PLAINTEXT)

    with pytest.raises(EnvelopeDecryptionFailed):
        reader.open(fields, ROW)


@pytest.mark.parametrize(
    ("kind", "missing"),
    [
        (KINDS[0], slack_tokens.TokenKeyMissing),
        (KINDS[1], gitlab_tokens.TokenKeyMissing),
        (KINDS[2], urls.ChannelKeyMissing),
    ],
    ids=[kind.name for kind in KINDS],
)
def test_no_master_key_raises_the_module_own_error(
    monkeypatch: pytest.MonkeyPatch, kind: Kind, missing: type[Exception]
) -> None:
    monkeypatch.setenv("WEBHOOK_SIGNING_KEY", "")

    with pytest.raises(missing):
        kind.seal(ROW, PLAINTEXT)
