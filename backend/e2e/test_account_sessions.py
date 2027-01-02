"""A browser's session stays tied to the account its access token names.

The web client reads the account out of every access token it is handed. These cases
drive the deployed page against the real identity service: a password sign-in, a reload
and a token refresh all keep the person signed in, and an answer whose token names no
account ends on the sign-in form with an error, without loading the page over and over.
A person who signs out can sign in again in the same browser.

Every token is issued by the running stack. Only the refusal cases change one, on its
way back to the browser.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, Final

import pytest
from webbpulse.e2e.browser import browser_is_available, sign_in

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page, Request, Response, Route
    from webbpulse.e2e.gate import GateCookies

pytestmark = [pytest.mark.e2e_writes]

LOGIN_ROUTE: Final = "**/api/auth/login"
"""The route a password sign-in is sent to."""

LOGOUT_ROUTE: Final = "**/api/auth/logout"
"""The route a sign-out is sent to."""

REFRESH_ROUTE: Final = "**/api/auth/refresh"
"""The route a page load and an expired token both ask for a new token."""

REFRESH_PATH: Final = "/api/auth/refresh"
"""The path of every token refresh."""

SIGNED_IN_READ_PAGE: Final = "/security"
"""A page that reads the person's own settings, whether or not they have a workspace."""

HTTP_ERROR: Final = 400
"""The lowest status that is an error."""

SETTLE_MS: Final = 3000
"""How long a page is watched after a refusal, which is longer than a reload takes to start."""

MAX_LOADS: Final = 2
"""The most documents a refused page load may ask for: its own and the sign-in page's."""


@pytest.fixture(scope="session", autouse=True)
def deployed_runs_have_a_browser(e2e_env: Any) -> None:
    """Fail on a deployed environment with no browser, where the shared fixture would skip.

    Args:
        e2e_env: The run's environment.
    """
    if e2e_env.is_local:
        return
    missing = browser_is_available(e2e_env.browser_name, headless=e2e_env.headless, channel=e2e_env.browser_channel)
    if missing:
        pytest.fail(f"These cases must run against a deployed environment: {missing}")


@pytest.fixture
def account_page(browser: Browser, e2e_env: Any, gate_cookies: GateCookies | None) -> Iterator[Page]:
    """A page in a fresh context, signed in to nothing.

    Service workers are blocked so every request the page makes passes through its routes.

    Args:
        browser: The run's browser.
        e2e_env: The run's environment.
        gate_cookies: The staging web gate cookies, or None where there is no gate.

    Yields:
        The page.
    """
    context = browser.new_context(base_url=e2e_env.web_base_url, service_workers="block")
    context.set_default_timeout(e2e_env.browser_timeout_ms)
    if gate_cookies is not None:
        for cookie in gate_cookies.as_playwright_cookies():
            context.add_cookies(
                [
                    {
                        "name": str(cookie["name"]),
                        "value": str(cookie["value"]),
                        "domain": str(cookie["domain"]),
                        "path": "/",
                        "expires": float(cookie["expires"]),
                        "httpOnly": True,
                        "secure": True,
                        "sameSite": "Lax",
                    }
                ]
            )
    try:
        yield context.new_page()
    finally:
        context.close()


def _without_account(token: str) -> str:
    """The token with its account removed from the claims.

    Args:
        token: An access token the stack issued.

    Returns:
        The same token naming no account. Its signature no longer matches.
    """
    header, payload, signature = token.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims.pop("sub")
    unnamed = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"{header}.{unnamed}.{signature}"


def _answer_without_account(route: Route) -> None:
    """Let a token request reach the stack, and remove the account from the token it answers.

    Args:
        route: The intercepted request.
    """
    response = route.fetch()
    body = response.json()
    body["access_token"] = _without_account(body["access_token"])
    route.fulfill(response=response, json=body)


def _watch_loads(page: Page) -> list[str]:
    """Record every document the page asks for from now on.

    Args:
        page: The page to watch.

    Returns:
        A list that grows by one address per document.
    """
    loads: list[str] = []

    def record(request: Request) -> None:
        """Keep the request's address when it is for the page itself."""
        if request.is_navigation_request() and request.frame == page.main_frame:
            loads.append(request.url.split("?")[0])

    page.on("request", record)
    return loads


def _assert_refused(page: Page, login_form: Any) -> None:
    """The page shows the sign-in form with an error, and nobody signed in.

    Args:
        page: The page.
        login_form: The product's login form locators.
    """
    page.wait_for_selector(login_form.submit, state="visible")
    alert = page.get_by_role("alert").filter(has_text="sign").or_(page.get_by_role("alert").filter(has_text="Sign"))
    alert.first.wait_for(state="visible")
    page.wait_for_timeout(SETTLE_MS)
    assert page.locator(login_form.submit).is_visible(), "the sign-in form went away after the refusal."
    assert not page.locator(login_form.signed_in_marker).is_visible(), "a token naming no account signed somebody in."


def test_a_password_sign_in_survives_a_reload_and_an_expired_token(
    account_page: Page, e2e_env: Any, login_form: Any, credentials: Any
) -> None:
    """The person stays signed in through a reload, and after their access token stops working.

    Every signed-in read with the page's first token is answered 401, as an expired one is.
    The client then asks the real service for a new token, and the real API accepts it.
    """
    sign_in(account_page, login_form, e2e_env, credentials)
    account_page.reload()
    account_page.wait_for_selector(login_form.signed_in_marker, state="visible")

    expired: list[str] = []
    refused: list[str] = []
    refreshes: list[int] = []
    renewed: list[int] = []

    def refuse_first_token(route: Route) -> None:
        """Answer a read with the page's first token 401, and let everything else through."""
        request = route.request
        bearer = request.headers.get("authorization")
        if request.method != "GET" or bearer is None:
            route.fallback()
            return
        if not expired:
            expired.append(bearer)
        if bearer != expired[0]:
            route.fallback()
            return
        refused.append(request.url)
        response = route.fetch()
        route.fulfill(response=response, status=401, json={"success": False, "message": "expired"})

    def record(response: Response) -> None:
        """Keep each refresh's status, and the status of each read with a newer token."""
        request = response.request
        bearer = request.headers.get("authorization")
        if response.url.split("?")[0].endswith(REFRESH_PATH) and request.method == "POST":
            refreshes.append(response.status)
        elif request.method == "GET" and expired and bearer is not None and bearer != expired[0]:
            renewed.append(response.status)

    account_page.route("**/api/**", refuse_first_token)
    account_page.on("response", record)
    loads = _watch_loads(account_page)
    account_page.goto(SIGNED_IN_READ_PAGE)
    account_page.wait_for_selector(login_form.signed_in_marker, state="visible")
    account_page.wait_for_timeout(SETTLE_MS)

    assert refused, "the page sent no signed-in read, so no expired token was proved."
    assert refreshes == [200, 200], f"the page load and the expired token should each refresh once, got {refreshes}."
    assert renewed, "no read was sent with the new token."
    assert all(status < HTTP_ERROR for status in renewed), f"reads with the new token answered {renewed}."
    assert len(loads) == 1, f"the page loaded {len(loads)} times: {loads}"
    assert account_page.locator(login_form.signed_in_marker).is_visible(), "the refresh signed the person out."


def test_a_sign_in_naming_no_account_is_refused(account_page: Page, login_form: Any, credentials: Any) -> None:
    """A sign-in answered with a token naming no account shows an error and signs nobody in."""
    account_page.route(LOGIN_ROUTE, _answer_without_account)
    loads = _watch_loads(account_page)
    account_page.goto(login_form.path, wait_until="domcontentloaded")
    account_page.fill(login_form.email, credentials.email)
    account_page.fill(login_form.password, credentials.password)
    with account_page.expect_response(LOGIN_ROUTE) as answer:
        account_page.click(login_form.submit)
    assert answer.value.status == 200, f"the sign-in answered {answer.value.status}, so its token was never read."

    _assert_refused(account_page, login_form)
    assert len(loads) == 1, f"the refused sign-in loaded the page {len(loads)} times: {loads}"


def test_a_page_load_naming_no_account_is_refused(
    account_page: Page, e2e_env: Any, login_form: Any, credentials: Any
) -> None:
    """A page load answered with a token naming no account ends on the sign-in form, without a loop."""
    sign_in(account_page, login_form, e2e_env, credentials)
    account_page.route(REFRESH_ROUTE, _answer_without_account)
    loads = _watch_loads(account_page)
    account_page.reload(wait_until="domcontentloaded")

    _assert_refused(account_page, login_form)
    assert 1 <= len(loads) <= MAX_LOADS, f"the refused page load asked for {len(loads)} documents: {loads}"


def test_a_person_can_sign_in_again_after_signing_out(
    account_page: Page, e2e_env: Any, login_form: Any, credentials: Any
) -> None:
    """Signing out ends the session, and the next sign-in in the same browser holds through a reload."""
    sign_in(account_page, login_form, e2e_env, credentials)
    account_page.goto(SIGNED_IN_READ_PAGE)
    with account_page.expect_response(LOGOUT_ROUTE) as answer:
        account_page.get_by_test_id("sign-out").click()
    assert answer.value.ok, f"the sign-out answered {answer.value.status}."
    account_page.wait_for_selector(login_form.signed_in_marker, state="detached")

    account_page.goto(SIGNED_IN_READ_PAGE)
    account_page.wait_for_selector(login_form.submit, state="visible")
    assert not account_page.locator(login_form.signed_in_marker).is_visible(), "a page load undid the sign-out."

    sign_in(account_page, login_form, e2e_env, credentials)
    loads = _watch_loads(account_page)
    account_page.goto(SIGNED_IN_READ_PAGE)
    account_page.wait_for_selector(login_form.signed_in_marker, state="visible")
    account_page.wait_for_timeout(SETTLE_MS)
    assert len(loads) == 1, f"the page loaded {len(loads)} times after the second sign-in: {loads}"
    assert account_page.locator(login_form.signed_in_marker).is_visible(), "the second sign-in did not hold."
