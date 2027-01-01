"""The Google Play upload: one edit, committed only after every step in it succeeded."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "upload_play_bundle.py"
EDIT = "androidpublisher/v3/applications/dev.standupless.app/edits"
ROOT = "https://androidpublisher.googleapis.com"


def load_script() -> ModuleType:
    """Import the repository-root script by path, since it lives outside the backend package."""
    spec = importlib.util.spec_from_file_location("upload_play_bundle", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = load_script()


class FakePlay:
    """Google Play's edit routes, recording each call and optionally refusing one."""

    def __init__(self, *, refuse: str = "", bundle_answer: dict[str, object] | None = None) -> None:
        """Answer every call, except one whose URL ends with `refuse`."""
        self.calls: list[tuple[str, str, bytes]] = []
        self.refuse = refuse
        self.bundle_answer: dict[str, object] = {"versionCode": 41} if bundle_answer is None else bundle_answer

    def __call__(self, method: str, url: str, body: bytes, content_type: str) -> dict[str, object]:
        """Record the call and answer as Google does."""
        self.calls.append((method, url, body))
        if self.refuse and url.endswith(self.refuse):
            raise script.PlayError("POST answered 403: no access")
        if url.endswith("/edits"):
            return {"id": "e1"}
        return self.bundle_answer if "/bundles" in url else {}


@pytest.fixture
def arguments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A full command line over a small bundle, with a token in the environment."""
    bundle = tmp_path / "app.aab"
    bundle.write_bytes(b"bundle")
    monkeypatch.setenv("PLAY_ACCESS_TOKEN", "test-token")
    return [
        "--package=dev.standupless.app",
        f"--bundle={bundle}",
        "--track=internal",
        "--status=draft",
        "--name=1.0.0",
    ]


def test_uploads_releases_and_commits_in_one_edit(arguments: list[str]) -> None:
    """The track names the version code Google read, and the commit comes last."""
    play = FakePlay()

    assert script.main(arguments, sender=lambda _token: play) == 0

    assert [(method, url) for method, url, _ in play.calls] == [
        ("POST", f"{ROOT}/{EDIT}"),
        ("POST", f"{ROOT}/upload/{EDIT}/e1/bundles?uploadType=media"),
        ("PUT", f"{ROOT}/{EDIT}/e1/tracks/internal"),
        ("POST", f"{ROOT}/{EDIT}/e1:commit?changesInReviewBehavior=ERROR_IF_IN_REVIEW"),
    ]
    assert play.calls[1][2] == b"bundle"
    assert json.loads(play.calls[2][2]) == {
        "track": "internal",
        "releases": [{"name": "1.0.0", "status": "draft", "versionCodes": ["41"]}],
    }


def test_a_commit_refused_during_a_review_fails_the_job(
    arguments: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The review is left alone and the job says why it stopped."""
    play = FakePlay(refuse="ERROR_IF_IN_REVIEW")

    assert script.main(arguments, sender=lambda _token: play) == 1

    assert "no access" in capsys.readouterr().out


@pytest.mark.parametrize("refuse", ["/edits", "uploadType=media", "/tracks/internal"])
def test_a_refused_step_is_never_committed(
    arguments: list[str], refuse: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failure leaves the track alone, fails the job and says what Google answered."""
    play = FakePlay(refuse=refuse)

    assert script.main(arguments, sender=lambda _token: play) == 1

    assert not any(":commit" in url for _, url, _ in play.calls)
    assert "403: no access" in capsys.readouterr().out


def test_a_bundle_without_a_version_code_is_never_committed(arguments: list[str]) -> None:
    """Without the version code there is nothing to point the track at."""
    play = FakePlay(bundle_answer={})

    assert script.main(arguments, sender=lambda _token: play) == 1

    assert not any(":commit" in url for _, url, _ in play.calls)


def test_a_missing_token_calls_nothing(arguments: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """The job fails before it reaches Google."""
    monkeypatch.delenv("PLAY_ACCESS_TOKEN")
    play = FakePlay()

    assert script.main(arguments, sender=lambda _token: play) == 1

    assert play.calls == []


@pytest.mark.parametrize("swap", ["--track=production", "--status=inProgress"])
def test_only_testing_releases_are_accepted(arguments: list[str], swap: str) -> None:
    """The public track and staged rollouts cannot be named."""
    option = swap.split("=")[0]
    changed = [swap if argument.startswith(option) else argument for argument in arguments]

    with pytest.raises(SystemExit):
        script.main(changed, sender=lambda _token: FakePlay())
