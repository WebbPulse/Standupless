"""Upload a signed Android app bundle to a Google Play testing track.

Run from the repository root with a Play publisher access token in `PLAY_ACCESS_TOKEN`:

    python3 -I scripts/upload_play_bundle.py --package dev.standupless.app \
        --bundle app.aab --track internal --status draft --name 1.0.0

Google Play groups changes into an edit, and nothing in an edit takes effect until it is
committed. The script opens one, uploads the bundle, points the track at it and commits, so a
failure at any step leaves the track as it was. A commit is refused while Google is reviewing
other changes, so an upload never cancels a review. Google refuses an app's very first bundle here:
that one is uploaded by hand in Play Console.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote

API_ROOT = "https://androidpublisher.googleapis.com"
TOKEN_VARIABLE = "PLAY_ACCESS_TOKEN"
TIMEOUT_SECONDS = 300
COMMIT_QUERY = "changesInReviewBehavior=ERROR_IF_IN_REVIEW"
"""Makes a commit fail during a review, where Google's default cancels the review and resubmits."""

TRACKS = ("internal",)
STATUSES = ("draft", "completed")

Json = dict[str, object]
Send = Callable[[str, str, bytes, str], Json]
"""Sends a method, a URL, a body and its content type, and returns the decoded answer."""


class PlayError(Exception):
    """Google Play refused a request or answered without a field the upload needs."""


def http_sender(token: str) -> Send:
    """Build the function that calls Google Play with one access token.

    Args:
        token: A short-lived access token with the Android Publisher scope.

    Returns:
        A function that sends one request and returns its JSON answer.
    """

    def send(method: str, url: str, body: bytes, content_type: str) -> Json:
        """Send one request, raising `PlayError` with Google's own reason when it is refused."""
        request = urllib.request.Request(
            url,
            data=body,
            method=method,
            headers={"Authorization": f"Bearer {token}", "Content-Type": content_type},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                answer = json.loads(response.read())
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:1000]
            raise PlayError(f"{method} answered {error.code}: {detail}") from error
        except urllib.error.URLError as error:
            raise PlayError(f"{method} did not reach Google Play: {error.reason}") from error
        if not isinstance(answer, dict):
            raise PlayError(f"{method} answered something other than an object")
        return answer

    return send


def release_body(track: str, version_code: int, status: str, name: str) -> Json:
    """Describe the one release a track should hold.

    Args:
        track: The testing track.
        version_code: The uploaded bundle's version code.
        status: `draft` to wait for a person in Play Console, `completed` to reach testers.
        name: The release name shown in Play Console.

    Returns:
        The body for the track update.
    """
    return {
        "track": track,
        "releases": [{"name": name, "status": status, "versionCodes": [str(version_code)]}],
    }


def upload(send: Send, *, package: str, bundle: bytes, track: str, status: str, name: str) -> int:
    """Upload a bundle and release it to a track in one edit.

    Args:
        send: Sends one request to Google Play.
        package: The app's package name.
        bundle: The signed app bundle.
        track: The testing track.
        status: The release status, `draft` or `completed`.
        name: The release name.

    Returns:
        The version code Google read from the bundle.

    Raises:
        PlayError: When Google refuses a step or its answer lacks the edit or version code.
    """
    app = f"androidpublisher/v3/applications/{quote(package, safe='')}"
    edit_id = send("POST", f"{API_ROOT}/{app}/edits", b"{}", "application/json").get("id")
    if not isinstance(edit_id, str) or not edit_id:
        raise PlayError("the new edit has no id")
    edit = f"{app}/edits/{quote(edit_id, safe='')}"
    uploaded = send(
        "POST",
        f"{API_ROOT}/upload/{edit}/bundles?uploadType=media",
        bundle,
        "application/octet-stream",
    )
    version_code = uploaded.get("versionCode")
    if not isinstance(version_code, int):
        raise PlayError("the uploaded bundle has no version code")
    body = json.dumps(release_body(track, version_code, status, name)).encode()
    send("PUT", f"{API_ROOT}/{edit}/tracks/{quote(track, safe='')}", body, "application/json")
    send("POST", f"{API_ROOT}/{edit}:commit?{COMMIT_QUERY}", b"", "application/json")
    return version_code


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Read the command line.

    Args:
        argv: The arguments after the program name.

    Returns:
        The parsed arguments.
    """
    parser = argparse.ArgumentParser(description="Upload an Android app bundle to Google Play.")
    parser.add_argument("--package", required=True)
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--track", required=True, choices=TRACKS)
    parser.add_argument("--status", required=True, choices=STATUSES)
    parser.add_argument("--name", required=True)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None, sender: Callable[[str], Send] = http_sender) -> int:
    """Upload the bundle named on the command line.

    Args:
        argv: The arguments, or None for the process's own.
        sender: Builds the request function from the access token.

    Returns:
        0 when the release was committed, 1 when it was not.
    """
    args = parse_args(sys.argv[1:] if argv is None else argv)
    token = os.environ.get(TOKEN_VARIABLE, "")
    if not token:
        print(f"::error::{TOKEN_VARIABLE} is not set")
        return 1
    try:
        version_code = upload(
            sender(token),
            package=args.package,
            bundle=args.bundle.read_bytes(),
            track=args.track,
            status=args.status,
            name=args.name,
        )
    except (OSError, PlayError) as error:
        print(f"::error::the Google Play upload failed: {' '.join(str(error).split())}")
        return 1
    print(f"Uploaded version code {version_code} to the {args.track} track as {args.status}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
