"""The repository calls Standupless makes on GitHub: issues, comments, labels, check runs and users.

Every repository scoped call is addressed as `/repositories/{repository_id}`, never
as `/repos/{owner}/{name}`. The numeric id survives a rename or a transfer, so a
renamed repository keeps syncing, while an owner and name copied into a row goes
stale and GitHub answers it with a redirect. The owner and name stay on the rows
for display only. The shared `webbpulse.integrations.github` client takes an owner
and name, so these calls are made here with its headers and its token exchange,
and a failure raises the shared `GitHubError` subclass for its status, so callers
already speak the upstream vocabulary.

Only a 2xx answer is a success. A redirect is raised as a `GitHubError` rather than
followed or read as an answer, because its body is not the resource asked for, and
reading it as one is how a comment that was never posted got saved as posted.

Rate limits are surfaced rather than slept through. A 429, or a 403 that says the
primary or secondary limit is spent, raises `GitHubRateLimited` carrying how long
GitHub asked for: its `Retry-After`, else the time to `X-RateLimit-Reset` when the
primary budget is spent, else the minute GitHub's documentation asks for after a
secondary limit. The events consumer hides the message for that long rather than
holding a Lambda open until the reset, which would spend the function's whole
timeout doing nothing.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime
from typing import Any, Mapping, Sequence
from urllib.parse import quote

import httpx
from webbpulse.http import parse_retry_after
from webbpulse.integrations.github import (
    ACCEPT,
    API_ROOT,
    API_VERSION,
    GitHubError,
    GitHubForbidden,
    GitHubNotFound,
    GitHubRateLimited,
    GitHubUnauthorized,
    GitHubUnavailable,
    GitHubUnprocessable,
)

from app.domains.integrations import github_api, github_budget

_log = logging.getLogger(__name__)

__all__ = [
    "GitHubError",
    "GitHubNotFound",
    "GitHubRateLimited",
    "GitHubUnprocessable",
    "add_labels",
    "create_check_run",
    "create_comment",
    "create_issue",
    "create_label",
    "delete_label",
    "get_issue",
    "get_pull_request",
    "get_repository",
    "installation_token",
    "list_check_runs",
    "list_comments",
    "list_labels",
    "pull_request_commit_messages",
    "remove_label",
    "repository_path",
    "update_comment",
    "update_issue",
    "update_label",
    "user_login",
]

TIMEOUT_SECONDS = 10.0

_KINDS: dict[int, type[GitHubError]] = {
    401: GitHubUnauthorized,
    403: GitHubForbidden,
    404: GitHubNotFound,
    422: GitHubUnprocessable,
}


def repository_path(repository_id: int | str) -> str:
    """The API path of one repository by its numeric id, refusing anything that is not one."""
    return f"/repositories/{_identifier(repository_id, 'repository_id')}"


def _identifier(value: int | str, what: str) -> str:
    """A positive integer id rendered for a URL path, refusing anything else."""
    text = str(value).strip()
    if not text.isdigit() or int(text) <= 0:
        raise ValueError(f"{what} must be a positive integer")
    return str(int(text))


def installation_token(installation_id: str) -> str:
    """An installation token for one unit of sync work, minted by the shared client and never stored."""
    with github_api.app_client() as client:
        return client.installation_token(installation_id)


SECONDARY_RATE_LIMIT_SECONDS = 60.0
"""How long to wait after a rate limit that names no delay, the minute GitHub's documentation asks for."""


def _rate_limited(response: httpx.Response) -> bool:
    """Whether a refusal is a rate limit rather than a permission problem."""
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    if response.headers.get("x-ratelimit-remaining") == "0" or "retry-after" in response.headers:
        return True
    return _secondary_limit(response)


def _secondary_limit(response: httpx.Response) -> bool:
    """Whether a refusal's body says a secondary rate limit was hit, which may carry no header at all."""
    try:
        body = response.json()
    except ValueError:
        return False
    message = body.get("message") if isinstance(body, Mapping) else None
    return isinstance(message, str) and "secondary rate limit" in message.lower()


def _seconds(raw: str | None) -> float | None:
    """A header's non-negative number, or `None` when it is absent or unreadable."""
    if raw is None:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if value >= 0 else None


def _retry_after(response: httpx.Response) -> float:
    """How many seconds to wait before calling again, in the order GitHub documents its signals.

    `Retry-After` wins when it is readable, as delta-seconds or an HTTP-date, through
    the shared `parse_retry_after`. With the primary budget spent the wait runs to
    `X-RateLimit-Reset`, at least a second. Anything else waits
    `SECONDARY_RATE_LIMIT_SECONDS`.

    Args:
        response: The rate limited response.

    Returns:
        The seconds to wait before calling GitHub again.
    """
    now = time.time()
    asked = parse_retry_after(response, now=datetime.fromtimestamp(now, UTC))
    if asked is not None:
        return asked
    reset = _seconds(response.headers.get("x-ratelimit-reset"))
    if response.headers.get("x-ratelimit-remaining") == "0" and reset is not None:
        return max(reset - now, 1.0)
    return SECONDARY_RATE_LIMIT_SECONDS


def _error_for(response: httpx.Response, method: str, path: str) -> GitHubError:
    """The shared `GitHubError` subclass a failed response maps to."""
    status = response.status_code
    message = f"{method} {path} answered {status}"
    context: dict[str, Any] = {"method": method, "path": path, "status_code": status}
    if _rate_limited(response):
        return GitHubRateLimited(message, retry_after=_retry_after(response), **context)
    if 300 <= status < 400:
        return GitHubError(f"{message}, a redirect rather than an answer", **context)
    if status >= 500:
        return GitHubUnavailable(message, **context)
    return _KINDS.get(status, GitHubError)(message, **context)


def _request(
    method: str,
    path: str,
    *,
    token: str,
    json: Mapping[str, Any] | None = None,
    client: httpx.Client | None = None,
) -> Any:
    """One GitHub call with the installation token, raising on anything but a 2xx.

    Redirects are not followed, so a 3xx raises like any other failure. The token
    never reaches a log line; a failure logs the method, the path and the status.
    Inside a `github_budget.capped` block the call is refused before it is made
    once the installation's budget or the block's deadline is spent.
    """
    headers = {"Accept": ACCEPT, "Authorization": f"Bearer {token}", "X-GitHub-Api-Version": API_VERSION}
    github_budget.before_call()
    owned = client is None
    http = client if client is not None else httpx.Client(timeout=TIMEOUT_SECONDS, follow_redirects=False)
    try:
        response = http.request(method, f"{API_ROOT}{path}", headers=headers, json=json, follow_redirects=False)
    except httpx.HTTPError as error:
        raise GitHubUnavailable(f"{method} {path} did not answer", method=method, path=path) from error
    finally:
        if owned:
            http.close()
    github_budget.after_call(response.headers)
    if not 200 <= response.status_code < 300:
        error = _error_for(response, method, path)
        _log.warning(
            "GitHub refused a repository call.",
            extra={
                "event": "integrations.sync.github_error",
                "method": method,
                "path": path,
                "status": response.status_code,
                "rate_limited": isinstance(error, GitHubRateLimited),
                "redirected": 300 <= response.status_code < 400,
            },
        )
        raise error
    if not response.content:
        return None
    return response.json()


def _object(body: Any, what: str) -> Mapping[str, Any]:
    """A response body that must be an object."""
    if not isinstance(body, Mapping):
        raise GitHubError(f"the {what} call answered no object")
    return body


def create_issue(
    token: str,
    repository_id: str,
    *,
    title: str,
    body: str,
    labels: Sequence[str] = (),
    assignees: Sequence[str] = (),
    client: httpx.Client | None = None,
) -> Mapping[str, Any]:
    """Open one issue in a repository and answer GitHub's record of it."""
    payload: dict[str, Any] = {"title": title, "body": body}
    if labels:
        payload["labels"] = list(labels)
    if assignees:
        payload["assignees"] = list(assignees)
    path = f"{repository_path(repository_id)}/issues"
    return _numbered(_request("POST", path, token=token, json=payload, client=client), "issue", "number")


def update_issue(
    token: str,
    repository_id: str,
    number: int,
    changes: Mapping[str, Any],
    *,
    client: httpx.Client | None = None,
) -> Mapping[str, Any]:
    """Patch one issue with the given fields and answer GitHub's record of it."""
    path = f"{repository_path(repository_id)}/issues/{_identifier(number, 'number')}"
    return _numbered(_request("PATCH", path, token=token, json=dict(changes), client=client), "issue", "number")


def create_comment(
    token: str,
    repository_id: str,
    number: int,
    body: str,
    *,
    client: httpx.Client | None = None,
) -> Mapping[str, Any]:
    """Post one comment on an issue or pull request and answer GitHub's record of it, id included."""
    path = f"{repository_path(repository_id)}/issues/{_identifier(number, 'number')}/comments"
    return _numbered(_request("POST", path, token=token, json={"body": body}, client=client), "comment", "id")


def update_comment(
    token: str,
    repository_id: str,
    comment_id: str,
    body: str,
    *,
    client: httpx.Client | None = None,
) -> Mapping[str, Any]:
    """Replace one issue comment's body and answer GitHub's record of it."""
    path = f"{repository_path(repository_id)}/issues/comments/{_identifier(comment_id, 'comment_id')}"
    return _numbered(_request("PATCH", path, token=token, json={"body": body}, client=client), "comment", "id")


def create_check_run(
    token: str,
    repository_id: str,
    *,
    name: str,
    head_sha: str,
    conclusion: str,
    title: str,
    summary: str,
    client: httpx.Client | None = None,
) -> Mapping[str, Any]:
    """Set one completed check run on a commit and answer GitHub's record of it."""
    payload = {
        "name": name,
        "head_sha": head_sha,
        "status": "completed",
        "conclusion": conclusion,
        "output": {"title": title, "summary": summary},
    }
    path = f"{repository_path(repository_id)}/check-runs"
    return _numbered(_request("POST", path, token=token, json=payload, client=client), "check run", "id")


def _numbered(body: Any, what: str, field: str) -> Mapping[str, Any]:
    """A response object that must carry a positive integer `field`, or the call did not happen."""
    record = _object(body, what)
    value = record.get(field)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise GitHubError(f"the {what} call answered no {field}")
    return record


def get_issue(token: str, repository_id: str, number: int, *, client: httpx.Client | None = None) -> Mapping[str, Any]:
    """One issue or pull request as the issues API answers it, its state and labels included."""
    path = f"{repository_path(repository_id)}/issues/{_identifier(number, 'number')}"
    return _numbered(_request("GET", path, token=token, client=client), "issue", "number")


def get_pull_request(
    token: str, repository_id: str, number: int, *, client: httpx.Client | None = None
) -> Mapping[str, Any]:
    """One pull request as the pulls API answers it, with its merge state, base repository and author association."""
    path = f"{repository_path(repository_id)}/pulls/{_identifier(number, 'number')}"
    return _numbered(_request("GET", path, token=token, client=client), "pull request", "number")


def _hex_color(color: str) -> str | None:
    """A `#rrggbb` color as the six lowercase hex digits GitHub expects, or `None` when it is not one."""
    hex_color = color.lstrip("#").lower()
    if len(hex_color) == 6 and all(char in "0123456789abcdef" for char in hex_color):
        return hex_color
    return None


def _label_body(color: str | None, description: str | None) -> dict[str, Any]:
    """The color and description fields of a label create or update, leaving out what is not given."""
    body: dict[str, Any] = {}
    if color is not None:
        hex_color = _hex_color(color)
        if hex_color is not None:
            body["color"] = hex_color
    if description is not None:
        body["description"] = description[:LABEL_DESCRIPTION_MAX]
    return body


LABEL_DESCRIPTION_MAX = 100
"""The longest label description GitHub accepts."""

LABEL_PAGE_SIZE = 100

LABEL_PAGES = 20
"""How many pages of repository labels a label sync reads."""


def create_label(
    token: str,
    repository_id: str,
    name: str,
    color: str,
    *,
    description: str | None = None,
    client: httpx.Client | None = None,
) -> bool:
    """Create one repository label, answering `False` when a label of that name already exists.

    GitHub answers a taken name with a 422, which is the outcome the caller wanted,
    so it is not raised. The color is sent as the six hex digits GitHub expects.
    """
    body: dict[str, Any] = {"name": name, **_label_body(color, description)}
    try:
        _request("POST", f"{repository_path(repository_id)}/labels", token=token, json=body, client=client)
    except GitHubUnprocessable:
        return False
    return True


def list_labels(token: str, repository_id: str, *, client: httpx.Client | None = None) -> list[Mapping[str, Any]]:
    """Every label of one repository, up to `LABEL_PAGES` pages, raising on a page that is not a list."""
    labels: list[Mapping[str, Any]] = []
    base = f"{repository_path(repository_id)}/labels"
    for page in range(1, LABEL_PAGES + 1):
        body = _request("GET", f"{base}?per_page={LABEL_PAGE_SIZE}&page={page}", token=token, client=client)
        if not isinstance(body, list):
            raise GitHubError("the label list call answered no list")
        batch = [entry for entry in body if isinstance(entry, Mapping)]
        labels.extend(batch)
        if len(batch) < LABEL_PAGE_SIZE:
            break
    return labels


def update_label(
    token: str,
    repository_id: str,
    name: str,
    *,
    new_name: str | None = None,
    color: str | None = None,
    description: str | None = None,
    client: httpx.Client | None = None,
) -> bool:
    """Rename, recolor or describe one repository label, answering `False` when it is not there."""
    body = _label_body(color, description)
    if new_name is not None and new_name != name:
        body["new_name"] = new_name
    if not body:
        return True
    path = f"{repository_path(repository_id)}/labels/{quote(name, safe='')}"
    try:
        _request("PATCH", path, token=token, json=body, client=client)
    except GitHubNotFound:
        return False
    return True


def delete_label(token: str, repository_id: str, name: str, *, client: httpx.Client | None = None) -> None:
    """Delete one repository label, treating one already gone as deleted."""
    path = f"{repository_path(repository_id)}/labels/{quote(name, safe='')}"
    try:
        _request("DELETE", path, token=token, client=client)
    except GitHubNotFound:
        return


def add_labels(
    token: str, repository_id: str, number: int, names: Sequence[str], *, client: httpx.Client | None = None
) -> None:
    """Add labels to one issue or pull request, keeping the labels it already carries."""
    if not names:
        return
    path = f"{repository_path(repository_id)}/issues/{_identifier(number, 'number')}/labels"
    _request("POST", path, token=token, json={"labels": list(names)}, client=client)


def remove_label(token: str, repository_id: str, number: int, name: str, *, client: httpx.Client | None = None) -> None:
    """Take one label off an issue or pull request, treating one already gone as removed."""
    path = f"{repository_path(repository_id)}/issues/{_identifier(number, 'number')}/labels/{quote(name, safe='')}"
    try:
        _request("DELETE", path, token=token, client=client)
    except GitHubNotFound:
        return


COMMENT_PAGE_SIZE = 100

COMMENT_PAGES = 10
"""How many pages of comments a backlink search reads before giving up and posting."""


def list_comments(
    token: str, repository_id: str, number: int, *, client: httpx.Client | None = None
) -> list[Mapping[str, Any]]:
    """An issue's comments, oldest first, up to `COMMENT_PAGES` pages.

    A page that is not a list raises rather than reading as no comments, so a
    backlink search never concludes a comment is missing from an answer it could
    not read.
    """
    comments: list[Mapping[str, Any]] = []
    base = f"{repository_path(repository_id)}/issues/{_identifier(number, 'number')}/comments"
    for page in range(1, COMMENT_PAGES + 1):
        body = _request("GET", f"{base}?per_page={COMMENT_PAGE_SIZE}&page={page}", token=token, client=client)
        if not isinstance(body, list):
            raise GitHubError("the comment list call answered no list")
        batch = [entry for entry in body if isinstance(entry, Mapping)]
        comments.extend(batch)
        if len(batch) < COMMENT_PAGE_SIZE:
            break
    return comments


ISSUE_PAGE_SIZE = 100
ISSUE_PAGES = 10


def list_issues_created_since(
    token: str, repository_id: str, since: datetime, *, client: httpx.Client | None = None
) -> list[Mapping[str, Any]]:
    """The issues opened in a repository at or after `since`, newest first, pull requests left out.

    Args:
        token: The installation token.
        repository_id: The repository's id.
        since: The earliest creation time to answer.
        client: An HTTP client to use instead of a new one.

    Returns:
        GitHub's records of the matching issues.

    Raises:
        GitHubError: A page was not a list, or `ISSUE_PAGES` pages did not reach
            back to `since`, so a search never concludes an issue is missing from
            a list it did not finish.
    """
    found: list[Mapping[str, Any]] = []
    base = f"{repository_path(repository_id)}/issues?state=all&sort=created&direction=desc"
    for page in range(1, ISSUE_PAGES + 1):
        body = _request("GET", f"{base}&per_page={ISSUE_PAGE_SIZE}&page={page}", token=token, client=client)
        if not isinstance(body, list):
            raise GitHubError("the issue list call answered no list")
        for entry in body:
            if not isinstance(entry, Mapping):
                continue
            if datetime.fromisoformat(str(entry.get("created_at"))) < since:
                return found
            if "pull_request" not in entry:
                found.append(entry)
        if len(body) < ISSUE_PAGE_SIZE:
            return found
    raise GitHubError("the issue list did not reach back far enough")


COMMIT_PAGE_SIZE = 100
PULL_COMMITS_LIMIT = 250
"""The most commits GitHub lists for one pull request; a longer one is read through a compare."""
COMPARE_PAGES = 50


def _commit_messages(entries: Any, what: str) -> list[str]:
    """The messages of one page of commit objects."""
    if not isinstance(entries, list):
        raise GitHubError(f"the {what} call answered no commit list")
    messages: list[str] = []
    for entry in entries:
        commit = entry.get("commit") if isinstance(entry, Mapping) else None
        if isinstance(commit, Mapping):
            messages.append(str(commit.get("message") or ""))
    return messages


def _is_sha(value: str) -> bool:
    """Whether a value is a git object id safe to put in a URL path."""
    return 7 <= len(value) <= 64 and all(character in "0123456789abcdef" for character in value)


def pull_request_commit_messages(
    token: str,
    repository_id: int | str,
    number: int | str,
    *,
    base_sha: str = "",
    head_sha: str = "",
    client: httpx.Client | None = None,
) -> list[str]:
    """Every commit message on one pull request, which its webhook payload does not carry.

    The pull request commit list stops at 250 commits, so a longer one, such as a
    promotion carrying a release's worth of merges, is read again through a compare
    of its base and head, which pages past that limit.
    """
    base = f"{repository_path(repository_id)}/pulls/{_identifier(number, 'number')}/commits"
    messages: list[str] = []
    for page in range(1, PULL_COMMITS_LIMIT // COMMIT_PAGE_SIZE + 2):
        batch = _commit_messages(
            _request("GET", f"{base}?per_page={COMMIT_PAGE_SIZE}&page={page}", token=token, client=client),
            "pull request commits",
        )
        messages.extend(batch)
        if len(batch) < COMMIT_PAGE_SIZE:
            break
    if len(messages) < PULL_COMMITS_LIMIT or not (_is_sha(base_sha) and _is_sha(head_sha)):
        return messages

    compare = f"{repository_path(repository_id)}/compare/{base_sha}...{head_sha}"
    compared: list[str] = []
    for page in range(1, COMPARE_PAGES + 1):
        body = _object(
            _request("GET", f"{compare}?per_page={COMMIT_PAGE_SIZE}&page={page}", token=token, client=client),
            "compare",
        )
        batch = _commit_messages(body.get("commits"), "compare")
        compared.extend(batch)
        if len(batch) < COMMIT_PAGE_SIZE:
            break
    return compared if len(compared) > len(messages) else messages


CHECK_RUN_PAGES = 10
"""How many pages of a commit's check runs are read, a thousand runs, far beyond any real pipeline."""


def list_check_runs(
    token: str,
    repository_id: int | str,
    head_sha: str,
    *,
    client: httpx.Client | None = None,
) -> list[Mapping[str, Any]]:
    """The latest run of every check on one commit, paged through.

    GitHub answers the newest run per check name by default, which is the run a
    pull request's check state follows.
    """
    if not _is_sha(head_sha):
        raise ValueError("head_sha must be a git object id")
    path = f"{repository_path(repository_id)}/commits/{head_sha}/check-runs"
    runs: list[Mapping[str, Any]] = []
    for page in range(1, CHECK_RUN_PAGES + 1):
        body = _object(
            _request("GET", f"{path}?per_page={COMMIT_PAGE_SIZE}&page={page}", token=token, client=client),
            "check runs",
        )
        raw = body.get("check_runs")
        batch = [run for run in raw if isinstance(run, Mapping)] if isinstance(raw, list) else []
        runs.extend(batch)
        if len(batch) < COMMIT_PAGE_SIZE:
            break
    return runs


COMPARE_COMMITS_LIMIT = 1000
"""How many commits of a deployment's range are read; a longer range keeps its newest."""


def _commit_pairs(entries: Any, what: str) -> list[tuple[str, str]]:
    """The sha and message of each commit object on one page."""
    if not isinstance(entries, list):
        raise GitHubError(f"the {what} call answered no commit list")
    pairs: list[tuple[str, str]] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        commit = entry.get("commit")
        message = str(commit.get("message") or "") if isinstance(commit, Mapping) else ""
        pairs.append((str(entry.get("sha") or "").lower(), message))
    return pairs


def compare_commits(
    token: str,
    repository_id: int | str,
    base_sha: str,
    head_sha: str,
    *,
    client: httpx.Client | None = None,
) -> list[tuple[str, str]]:
    """The sha and message of every commit after `base_sha` up to `head_sha`, oldest first.

    This is a deployment's range: what reached an environment since the commit it
    was last deployed at. The read stops at `COMPARE_COMMITS_LIMIT` commits.
    """
    if not (_is_sha(base_sha) and _is_sha(head_sha)):
        raise ValueError("a compare needs two commit shas")
    compare = f"{repository_path(repository_id)}/compare/{base_sha}...{head_sha}"
    pairs: list[tuple[str, str]] = []
    for page in range(1, COMPARE_COMMITS_LIMIT // COMMIT_PAGE_SIZE + 1):
        body = _object(
            _request("GET", f"{compare}?per_page={COMMIT_PAGE_SIZE}&page={page}", token=token, client=client),
            "compare",
        )
        batch = _commit_pairs(body.get("commits"), "compare")
        pairs.extend(batch)
        if len(batch) < COMMIT_PAGE_SIZE:
            break
    return pairs


def commit(token: str, repository_id: int | str, sha: str, *, client: httpx.Client | None = None) -> tuple[str, str]:
    """The sha and message of one commit, for a deployment with no earlier one to compare with."""
    if not _is_sha(sha):
        raise ValueError("a commit read needs a commit sha")
    response = _request("GET", f"{repository_path(repository_id)}/commits/{sha}", token=token, client=client)
    body = _object(response, "commit")
    pairs = _commit_pairs([body], "commit")
    return pairs[0] if pairs else (sha.lower(), "")


def user_login(token: str, github_user_id: str, *, client: httpx.Client | None = None) -> str:
    """The current login of one GitHub account, read by its stable numeric id.

    An OAuth link stores the id, not the login, because a login can be renamed;
    assigning on GitHub takes the login, so it is read at the moment it is needed.
    """
    body = _object(_request("GET", f"/user/{github_user_id}", token=token, client=client), "user")
    return str(body.get("login", ""))


def get_repository(token: str, reference: str, *, client: httpx.Client | None = None) -> Mapping[str, Any]:
    """One repository by its numeric id or its owner/name, as the installation's token can read it.

    The owner/name form is the one lookup addressed as `/repos/{owner}/{name}`,
    because a person naming a repository the rows have not learned has no id to
    give; a renamed repository answers a redirect, which raises like any refusal.
    """
    text = str(reference).strip()
    if text.isdigit():
        path = repository_path(text)
    else:
        owner, _, name = text.partition("/")
        if not owner or not name or "/" in name:
            raise ValueError("a repository is a numeric id or owner/name")
        path = f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}"
    return _numbered(_request("GET", path, token=token, client=client), "repository", "id")
