"""The throwaway local GitHub App key the e2e stack signs App JWTs with."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from scripts.write_local_github_key import generate_key, main, settings


def test_generated_key_is_a_pkcs8_rsa_key_of_at_least_3072_bits() -> None:
    """The key loads as PKCS#8 RSA and meets the 3072 bit minimum."""
    pem = generate_key()
    assert pem.startswith("-----BEGIN PRIVATE KEY-----")
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    assert isinstance(key, rsa.RSAPrivateKey)
    assert key.key_size >= 3072


@pytest.fixture
def local_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings of a local stack, which the script requires."""
    monkeypatch.setattr(settings, "DYNAMODB_ENDPOINT_URL", "http://localhost:8001")


@pytest.mark.usefixtures("local_stack")
def test_output_keeps_the_key_out_of_the_job_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The key reaches only an owner-readable file, not the output or the job's environment."""
    github_env = tmp_path / "github_env"
    github_env.touch()
    monkeypatch.setenv("GITHUB_ENV", str(github_env))
    output = tmp_path / "key.pem"

    assert main(["--output", str(output)]) == 0

    assert output.read_text().startswith("-----BEGIN PRIVATE KEY-----")
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    printed = capsys.readouterr()
    assert "PRIVATE KEY" not in printed.out + printed.err
    assert github_env.read_text() == ""


@pytest.mark.usefixtures("local_stack")
def test_output_refuses_a_file_that_exists(tmp_path: Path) -> None:
    """An existing file is left alone rather than overwritten or given the key."""
    output = tmp_path / "key.pem"
    output.write_text("kept")
    with pytest.raises(FileExistsError):
        main(["--output", str(output)])
    assert output.read_text() == "kept"


def test_refuses_outside_a_local_stack(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a local DynamoDB endpoint no key is written."""
    monkeypatch.setattr(settings, "DYNAMODB_ENDPOINT_URL", "")
    output = tmp_path / "key.pem"
    assert main(["--output", str(output)]) == 1
    assert not output.exists()


def test_ci_hands_the_key_over_through_the_file() -> None:
    """CI uses the output file, so no step carries the key in the environment GitHub prints."""
    workflow = (Path(__file__).resolve().parents[3] / ".github/workflows/ci.yml").read_text()
    path = '"$RUNNER_TEMP/local-github-app-key.pem"'
    assert f"write_local_github_key.py --output {path}" in workflow
    assert f'GITHUB_PRIVATE_KEY="$(cat {path})"' in workflow
