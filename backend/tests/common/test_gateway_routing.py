"""Every served route must be reachable through the gateway, under the right authorizer.

A route the application serves is only served in production if API Gateway declares
a route key that reaches it. The two are written in different files in different
languages, so a domain can grow a route the gateway never routes, and the request
then dies at the edge with a bare 404 that no backend test can see. That is exactly
how `GET /api/users/me` presented in staging.

The gateway's own enforcement is the second half: the generated prefixes carry
`require_identity_jwt`, which is what puts a route key in the access gate's list of
keys that must present an identity token. A prefix that lost the attribute would
leave every route under it reachable without one.

`terraform/apigateway.tf` is parsed with the same regex technique
`test_domain_registry.py` uses on `lambda_domains.tf`, so nothing here needs the
terraform binary or a plan.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

TERRAFORM = Path(__file__).resolve().parents[2].parent / "terraform" / "apigateway.tf"

CONTRACT = Path(__file__).with_name("route_contract.json")

OPENAPI = Path(__file__).resolve().parents[2] / "openapi.json"

PUBLIC = "public"

INTERNAL = "internal"

UNROUTED_BY_DESIGN: "dict[tuple[str, str], str]" = {
    ("POST", "/api/github/webhooks"): (
        "declared as its own explicit route key with authorization_type NONE, because "
        "GitHub posts it directly carrying only an HMAC over the raw body."
    ),
    ("GET", "/api/github/callback"): (
        "declared as its own explicit route key with authorization_type NONE, because "
        "the install callback arrives as a browser redirect carrying only the signed state."
    ),
}
"""Contract routes no generated prefix covers, each with why.

Every entry is a deliberate statement, routed by its own explicit key, which this
test reads separately. A gap that gets fixed deletes its entry, and the staleness
test below fails if anyone forgets to: that is what removed the /api/invites/accept
entry once #4 routed it, and the /api/shared entries once the greedy
`ANY /api/shared/{proxy+}` key was read as covering them.
"""


def _terraform_source() -> str:
    """The gateway configuration's text, skipping when the tree is not present."""
    if not TERRAFORM.exists():
        pytest.skip("terraform/apigateway.tf is not present")
    return TERRAFORM.read_text()


def _block(source: str, name: str) -> str:
    """The body of one top level `local` assignment that opens a brace.

    Matched on the two-space indentation the file is written with, which is what
    bounds the block without needing an HCL parser.
    """
    match = re.search(rf"^  {re.escape(name)}\s*=\s*\{{(.*?)^  \}}", source, re.S | re.M)
    assert match, f"apigateway.tf declares no {name}"
    return match.group(1)


def _generated_prefixes(source: str) -> "dict[str, str]":
    """Every path prefix a domain's route keys are generated from, mapped to its domain."""
    block = _block(source, "lambda_domain_path_prefixes")
    prefixes: dict[str, str] = {}
    for match in re.finditer(r"^\s{4}(\w+)\s*=\s*\[(.*?)\]", block, re.S | re.M):
        for path in re.findall(r'"([^"]+)"', match.group(2)):
            prefixes[path] = match.group(1)
    assert prefixes, "no path prefixes were parsed out of lambda_domain_path_prefixes"
    return prefixes


def _unauthenticated_prefixes(source: str) -> "frozenset[str]":
    """The prefixes whose generated keys deliberately carry no identity requirement."""
    match = re.search(r"unauthenticated_route_prefixes\s*=\s*\[([^\]]*)\]", source)
    assert match, "apigateway.tf declares no unauthenticated_route_prefixes"
    return frozenset(re.findall(r'"([^"]+)"', match.group(1)))


def _explicit_route_keys(source: str) -> "dict[tuple[str, str], str]":
    """Every hand written route key, mapped to the attributes its declaration carries.

    Two forms exist. Most are `"METHOD /path" = { ... }`, where the attributes sit
    beside the key. The workspaces keys are instead listed as bare strings under
    `domain_identity_jwt_route_paths` and given their attributes by the merge below
    them, so that list is read separately and each of its keys takes the merge's
    attributes.
    """
    found: dict[tuple[str, str], str] = {}
    for match in re.finditer(r'"([A-Z]+) (/[^"]*)"\s*=\s*\{([^}]*)\}', source):
        found[(match.group(1), match.group(2))] = match.group(3)

    listed = _block(source, "domain_identity_jwt_route_paths")
    merge = re.search(
        r"^  domain_identity_jwt_route_keys\s*=\s*(.*?)^  #",
        source,
        re.S | re.M,
    )
    attributes = merge.group(1) if merge is not None else ""
    for match in re.finditer(r'"([A-Z]+) (/[^"]*)"', listed):
        found.setdefault((match.group(1), match.group(2)), attributes)
    return found


def _explicit_key_for(method: str, path: str, explicit: "dict[tuple[str, str], str]") -> "str | None":
    """The attributes of the explicit route key that routes this request, or None.

    An exact key wins over an `ANY` key for the same path, and either wins over a
    greedy `{proxy+}` key. Among greedy keys the longest base matches, which is how
    an HTTP API picks between overlapping keys: the most specific one takes the
    request.
    """
    for candidate in ((method, path), ("ANY", path)):
        if candidate in explicit:
            return explicit[candidate]
    greedy: list[tuple[str, str]] = []
    for key_method, key_path in explicit:
        if not key_path.endswith("/{proxy+}") or key_method not in (method, "ANY"):
            continue
        base = key_path[: -len("{proxy+}")]
        if path.startswith(base) and len(path) > len(base):
            greedy.append((key_method, key_path))
    if not greedy:
        return None
    return explicit[max(greedy, key=lambda key: len(key[1]))]


def _generated_merge(source: str) -> str:
    """The body of the `lambda_domain_generated_route_keys` merge expression.

    It is a `merge(flatten([...]))` rather than an object literal, so it is bounded
    by the next top level assignment instead of by a closing brace at this
    indentation.
    """
    match = re.search(
        r"^  lambda_domain_generated_route_keys\s*=\s*(.*?)^  \w+\s*=",
        source,
        re.S | re.M,
    )
    assert match, "apigateway.tf declares no lambda_domain_generated_route_keys"
    return match.group(1)


def _generated_keys_require_identity(source: str) -> bool:
    """Whether the generated key merge still attaches `require_identity_jwt`.

    The attribute is what puts a key in the access gate's enforced list, so losing
    it from the merge would silently unenforce every generated route at once.
    """
    return "require_identity_jwt" in _generated_merge(source)


def _contract_rows() -> "list[dict[str, str]]":
    """Every route the backend serves, with its authorization class."""
    return [{key: str(value) for key, value in row.items()} for row in json.loads(CONTRACT.read_text())]


def _covering_prefix(path: str, prefixes: "dict[str, str]") -> str:
    """The longest declared prefix that routes this path, or "" when none does.

    Longest wins because that is how an HTTP API picks between overlapping route
    keys: the most specific match takes the request.
    """
    matching = [prefix for prefix in prefixes if path == prefix or path.startswith(prefix + "/")]
    return max(matching, key=len) if matching else ""


def routed_rows() -> "list[tuple[str, str, str]]":
    """Every non-internal contract route, as method, path and authorization class."""
    return [(row["method"], row["path"], row["auth"]) for row in _contract_rows() if row["auth"] != INTERNAL]


def test_every_served_route_is_reachable_through_the_gateway() -> None:
    """A route the application serves is routed by a prefix or by its own explicit key.

    A route reaching neither is served by the Lambda and unreachable in production,
    which is a 404 at the edge for every caller of it.
    """
    source = _terraform_source()
    prefixes = _generated_prefixes(source)
    explicit = _explicit_route_keys(source)

    unrouted: list[str] = []
    for method, path, _ in routed_rows():
        if _covering_prefix(path, prefixes):
            continue
        if _explicit_key_for(method, path, explicit) is not None:
            continue
        if (method, path) in UNROUTED_BY_DESIGN:
            continue
        unrouted.append(f"{method} {path}")

    assert unrouted == [], (
        "these routes are served by a domain but no gateway route key reaches them, so "
        f"every request for them 404s at the edge: {sorted(unrouted)}"
    )


def test_the_unrouted_allowlist_names_only_routes_that_exist() -> None:
    """A stale allowlist entry would hide a route the gateway did start routing.

    An entry that no longer names a served route, or that names one a prefix now
    covers, is removed rather than carried, so the allowlist stays a list of live
    decisions.
    """
    source = _terraform_source()
    prefixes = _generated_prefixes(source)
    served = {(method, path) for method, path, _ in routed_rows()}
    explicit = _explicit_route_keys(source)

    stale: list[str] = []
    for method, path in UNROUTED_BY_DESIGN:
        if (method, path) not in served:
            stale.append(f"{method} {path} is allowlisted but no longer served")
        elif _covering_prefix(path, prefixes) and (method, path) not in explicit:
            stale.append(f"{method} {path} is allowlisted but a prefix now routes it")
        elif (method, path) not in explicit and _explicit_key_for(method, path, explicit) is not None:
            stale.append(f"{method} {path} is allowlisted but a greedy route key now routes it")

    assert stale == [], f"the unrouted allowlist is out of date: {sorted(stale)}"


def test_the_generated_route_keys_still_carry_the_identity_requirement() -> None:
    """The generated merge attaches `require_identity_jwt` to every authenticated prefix.

    Before this was generated, only five hand listed route keys carried it, so every
    other route was reachable at the gateway without an identity token. Losing the
    attribute from the merge would put the surface straight back there.
    """
    source = _terraform_source()
    assert _generated_keys_require_identity(source), (
        "lambda_domain_generated_route_keys no longer attaches require_identity_jwt, so no "
        "generated route key is in the access gate's enforced list."
    )


@pytest.mark.parametrize(("method", "path", "auth"), routed_rows(), ids=lambda value: str(value))
def test_the_gateway_agrees_with_the_routes_authorization_class(method: str, path: str, auth: str) -> None:
    """One route's authorization class agrees with the enforcement its route key carries.

    An `authenticated` or capability route must fall under a prefix the generated
    merge marks, or under an explicit key that marks itself. A `public` route must
    fall under neither, because a gateway that demanded a token would make an
    anonymous entry point unreachable for the caller it exists for.

    The assertion is that `require_identity_jwt` is declared on the key, not that it
    reads `true`: the attribute is rendered from `var.domain_jwt_enforced`, and it
    is its presence that puts the key in the gate Lambda's list. A key that lost the
    attribute is out of that list whatever the variable says.
    """
    source = _terraform_source()
    prefixes = _generated_prefixes(source)
    unauthenticated = _unauthenticated_prefixes(source)
    explicit = _explicit_route_keys(source)

    key = _explicit_key_for(method, path, explicit)
    prefix = _covering_prefix(path, prefixes)

    if key is not None:
        enforced = "require_identity_jwt" in key
        nothing_enforced = "authorization_type" in key and "NONE" in key
    elif prefix:
        enforced = prefix not in unauthenticated and _generated_keys_require_identity(source)
        nothing_enforced = prefix in unauthenticated
    else:
        pytest.skip(UNROUTED_BY_DESIGN.get((method, path), "no route key reaches this path"))

    if auth == PUBLIC:
        assert nothing_enforced or not enforced, (
            f"{method} {path} is served as public but its gateway route key requires an "
            "identity token, so the anonymous caller it exists for cannot reach it."
        )
        return

    assert enforced, (
        f"{method} {path} is served as {auth} but its gateway route key carries no identity "
        "requirement, so the access gate does not enforce a token on it."
    )


def _openapi_operations() -> "list[tuple[str, str, bool]]":
    """Every operation in the committed OpenAPI document, with whether it declares `security`.

    A non-empty `security` list is exactly what the shared e2e suite reads as "the
    gateway's identity authorizer guards this operation".
    """
    document = json.loads(OPENAPI.read_text())
    return [
        (method.upper(), path, bool(operation.get("security")))
        for path, item in document["paths"].items()
        for method, operation in item.items()
    ]


@pytest.mark.parametrize(("method", "path", "declared"), _openapi_operations(), ids=lambda value: str(value))
def test_the_openapi_security_agrees_with_the_gateway(method: str, path: str, declared: bool) -> None:
    """An operation declares `security` exactly when its gateway route key enforces identity.

    This is the production e2e check `test_authorizer_matches_the_operation`, read
    from source. Staging cannot run that check, because the access gate holds every
    route's only authorizer slot there, so without this test a disagreement first
    shows up in the production suite after release, as `POST /v1/alerts` did.
    `/api/auth` is skipped because its optional identity routes legitimately pair an
    open operation with an identity authorizer.
    """
    if path.startswith("/api/auth"):
        pytest.skip("the identity prefix carries optional identity routes")
    source = _terraform_source()
    prefixes = _generated_prefixes(source)
    unauthenticated = _unauthenticated_prefixes(source)
    explicit = _explicit_route_keys(source)

    key = _explicit_key_for(method, path, explicit)
    prefix = _covering_prefix(path, prefixes)
    if key is not None:
        enforced = "require_identity_jwt" in key
    elif prefix:
        enforced = prefix not in unauthenticated and _generated_keys_require_identity(source)
    else:
        pytest.skip(UNROUTED_BY_DESIGN.get((method, path), "no route key reaches this path"))

    assert declared == enforced, (
        f"{method} {path} declares security={declared} in openapi.json but its gateway route "
        f"key enforces identity={enforced}. The production e2e authorizer check fails on this "
        "pairing: declare security only where the gateway's identity authorizer guards the route."
    )


def _integration_of(attributes: str) -> str:
    """The domain an explicit route key's declaration integrates with, or "" when unnamed."""
    match = re.search(r'integration\s*=\s*"(\w+)"', attributes)
    return match.group(1) if match else ""


def test_every_served_route_reaches_the_function_that_serves_it() -> None:
    """The route key that wins a request integrates with the domain that serves the route.

    Coverage alone is not enough: a path under a broader prefix, such as the
    workspaces function's `/api/workspaces/{proxy+}`, is reached by some key, but
    the function behind it does not serve the route and answers a bare 404. That is
    how the share link routes presented in staging.
    """
    source = _terraform_source()
    prefixes = _generated_prefixes(source)
    explicit = _explicit_route_keys(source)

    misrouted: list[str] = []
    for row in _contract_rows():
        if row["auth"] == INTERNAL:
            continue
        method, path, domain = row["method"], row["path"], row["domain"]
        key = _explicit_key_for(method, path, explicit)
        if key is not None:
            reached = _integration_of(key)
            if reached and reached != domain:
                misrouted.append(f"{method} {path} reaches {reached}, served by {domain}")
            continue
        prefix = _covering_prefix(path, prefixes)
        if prefix and prefixes[prefix] != domain:
            misrouted.append(f"{method} {path} reaches {prefixes[prefix]}, served by {domain}")

    assert misrouted == [], (
        "these routes are routed to a function that does not serve them, so every request "
        f"for them 404s inside the wrong Lambda: {sorted(misrouted)}"
    )


@pytest.mark.parametrize("route_key", ["POST /api/auth/oauth/callback", "POST /api/auth/oauth/apple/notifications"])
def test_the_routes_apple_posts_to_stay_outside_the_access_gate(route_key: str) -> None:
    """Apple posts these cross-site with no gate cookie, so they must be explicit NONE keys.

    A key left to the `/api/auth` prefix resolves to the staging access gate, and the
    form post or notification would then die at the edge in staging only.
    """
    declaration = r'\s*=\s*\{\s*integration\s*=\s*"identity",\s*authorization_type\s*=\s*"NONE"\s*\}'
    pattern = f'"{re.escape(route_key)}"{declaration}'
    assert re.search(pattern, _terraform_source()), f"{route_key} is not an explicit NONE route on identity"


BACKEND_ROLES = TERRAFORM.with_name("lambda_backend_roles.tf")


def _string_list(source: str, name: str) -> "list[str]":
    """The quoted strings of the first list literal assigned to one local."""
    match = re.search(rf"^\s*{re.escape(name)}\s*=[^\[\n]*\[([^\]]*)\]", source, re.M)
    assert match, f"no list is assigned to {name}"
    return re.findall(r'"([^"]+)"', match.group(1))


def test_the_domains_moved_to_the_api_function_are_domains_it_serves() -> None:
    """Every domain whose routes integrate with the API function is one that function carries.

    The API function gets its environment and table grants from `backend_api_domains`,
    so a domain routed to it without being listed there would reach a function that
    cannot read that domain's tables.
    """
    source = _terraform_source()
    routed = _string_list(source, "backend_routed_domains")
    served = _string_list(BACKEND_ROLES.read_text(), "backend_api_domains")
    declared = _string_list(source, "routed_lambda_domains_declared")

    assert routed, "no domain is routed to the API function"
    assert set(routed) <= set(served), (
        f"routed to the API function but not served by it: {sorted(set(routed) - set(served))}"
    )
    assert set(routed) <= set(declared), (
        f"routed to the API function but not a gateway domain: {sorted(set(routed) - set(declared))}"
    )


def test_the_moved_domains_routes_integrate_with_the_api_function() -> None:
    """The route keys are remapped onto the `backend` integration the API function's alias backs."""
    source = _terraform_source()
    integrations = re.search(r"^  integrations = (.*?)^  default_integration", source, re.S | re.M)
    assert integrations, "module.api declares no integrations"
    assert "module.backend[0].http_api_integration" in integrations.group(1)
    assert re.search(r"^  routes = local\.api_route_keys$", source, re.M)
    assert re.search(r'contains\(local\.backend_routed_domains, route\.integration\) \? "backend"', source)


def test_slack_events_reach_their_own_function_where_the_dispatch_queue_exists() -> None:
    """`POST /api/slack/events` integrates with the Slack events function, which the API integrates.

    The function only queues, so it is routed only where the dispatch queue exists, and
    every other Slack route stays on the integrations function, which answers them inline.
    """
    source = _terraform_source()
    explicit = _explicit_route_keys(source)

    assert re.search(r"integration\s*=\s*local\.slack_events_integration\b", explicit[("POST", "/api/slack/events")])
    assert re.search(
        r'slack_events_integration\s*=\s*local\.slack_events_routed \? "integrations-slack-events" : "integrations"',
        source,
    )
    assert re.search(r"slack_events_routed\s*=\s*local\.github_queues_enabled\b", source)
    for path in ("/api/slack/commands", "/api/slack/interactions", "/api/slack/oauth/callback"):
        method = "GET" if path.endswith("callback") else "POST"
        assert _integration_of(explicit[(method, path)]) == "integrations"

    integrations = re.search(r"^  integrations = (.*?)^  default_integration", source, re.S | re.M)
    assert integrations, "module.api declares no integrations"
    assert "for name in local.routed_lambda_functions" in integrations.group(1)
    assert re.search(
        r"routed_lambda_functions\s*=\s*local\.image_functions_enabled \? concat\(local\.routed_lambda_domains, "
        r'local\.slack_events_routed \? \["integrations-slack-events"\] : \[\]\) : \[\]',
        source,
    )


DEPLOY_BACKEND = TERRAFORM.parents[1] / ".github" / "workflows" / "deploy-backend.yml"


def _deploy_smoke_inputs() -> "tuple[str, str]":
    """The API deploy's URL smoke variable expression and path, skipping when the workflow is absent.

    Returns:
        The `smoke-url-variable` value and the `smoke-path` value the API deploy job passes.
    """
    if not DEPLOY_BACKEND.exists():
        pytest.skip(".github/workflows/deploy-backend.yml is not present")
    workflow = DEPLOY_BACKEND.read_text()
    variable = re.search(r"^\s+smoke-url-variable:\s*(.+)$", workflow, re.M)
    path = re.search(r"^\s+smoke-path:\s*(\S+)$", workflow, re.M)
    assert variable and path, "deploy-backend.yml passes no smoke-url-variable and smoke-path"
    return variable.group(1).strip(), path.group(1).strip()


def test_the_deploy_url_smoke_never_probes_a_gated_route_on_staging() -> None:
    """The deploy's unauthenticated URL smoke must not run on staging against a route the gate guards.

    The smoke carries no gate cookie, and every route without an explicit NONE key
    resolves to the staging access gate's authorizer, which answers 403 after the
    aliases have already moved. So either the smoke path is an explicit NONE key, or
    the smoke URL is read only on main, where no gate is attached.
    """
    variable, path = _deploy_smoke_inputs()
    key = _explicit_route_keys(_terraform_source()).get(("GET", path))
    if key is not None and "authorization_type" in key and "NONE" in key:
        return
    assert "github.ref_name == 'main'" in variable and "|| ''" in variable, (
        f"the deploy smokes GET {path} unauthenticated on staging, where the access gate "
        f"answers 403 for it; read the smoke URL only on main (got {variable!r})."
    )
