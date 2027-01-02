"""Generate a throwaway RSA key and export it as `GITHUB_PRIVATE_KEY` for a local stack.

`settings.github_configured` is false without a private key, so every GitHub route
answers 503 and the `webbpulse.e2e` reachability group, which asserts that no route
answers 5xx, fails on all of them. The key is only ever used to sign an App JWT that
no GitHub API call is made with on a local stack, so a fresh one per run is enough
and nothing has to be shared or stored.

Generated rather than written into the workflow file, where a PEM would read like a
real credential. CI passes `--output` and starts the backend with the file's contents in
its environment. The key never goes through `GITHUB_ENV`, whose values GitHub prints in
the log of every later step. Without `--output` it is printed as a shell export for a
person to eval.

Local only. It refuses to run without `DYNAMODB_ENDPOINT_URL`, the same guard the
other local bootstrap scripts carry.

Usage, from backend/:
    DYNAMODB_ENDPOINT_URL=http://localhost:8001 python scripts/write_local_github_key.py
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.common.core.config import settings  # noqa: E402

VARIABLE = "GITHUB_PRIVATE_KEY"


def generate_key() -> str:
    """A fresh 3072 bit RSA private key in PKCS#8 PEM form, which is what PyJWT reads."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


def write_key(pem: str, output: Path) -> None:
    """Write the key to a new file that only its owner can read.

    Args:
        pem: The private key.
        output: Where to write it.

    Raises:
        FileExistsError: If the file already exists.
    """
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(pem)


def main(arguments: list[str] | None = None) -> int:
    """Generate the key and hand it over, or return 1 when this is not a local stack.

    Args:
        arguments: The command line, or None to read the process's own.

    Returns:
        The exit status.
    """
    parser = argparse.ArgumentParser(description="Generate a throwaway GitHub App key for a local stack.")
    parser.add_argument("--output", type=Path, help="Write the key to this new file instead of printing an export.")
    options = parser.parse_args(arguments)
    if not settings.DYNAMODB_ENDPOINT_URL:
        print(
            "DYNAMODB_ENDPOINT_URL is not set; refusing to plant a GitHub key outside a local stack.",
            file=sys.stderr,
        )
        return 1
    if options.output is None:
        print(f"export {VARIABLE}='{generate_key()}'")
        return 0
    write_key(generate_key(), options.output)
    print(f"Wrote {VARIABLE} for the local stack to {options.output}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
