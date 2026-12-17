/**
 * The navigation policy, kept free of Electron so every rule is a pure
 * function of a URL and the environment.
 *
 * The window only ever shows the app and API origins. An OAuth sign-in or an
 * integration install leaves them for the provider's pages, so a navigation
 * to the API's OAuth start route, or to an integration's install or link
 * page, opens a short provider flow in which the provider hosts are allowed
 * too, closed again as soon as the window lands back on the app origin.
 *
 * Integration installs stay in the window because the API binds each install
 * and link state to a cookie in the browser that asked for it. The system
 * browser has no such cookie, so a callback that landed there would be
 * refused.
 */

import type { Environment } from './environment';

/** The hosts an OAuth sign-in passes through. */
export const OAUTH_HOSTS: ReadonlySet<string> = new Set([
  'accounts.google.com',
  'accounts.youtube.com',
  'appleid.apple.com',
  'github.com',
]);

/** The hosts an integration install or link passes through. */
export const INTEGRATION_HOSTS: ReadonlySet<string> = new Set([
  'github.com',
  'slack.com',
  'discord.com',
]);

/** The parent domain of every Slack workspace's sign-in host. */
const SLACK_WORKSPACE_SUFFIX = '.slack.com';

/** The provider pages that start an integration install or link, by host. */
const INTEGRATION_STARTS: ReadonlyMap<string, RegExp> = new Map([
  ['github.com', /^\/apps\/[^/]+\/installations\/new\/?$/],
  ['slack.com', /^\/oauth\/v2\/authorize\/?$/],
  ['discord.com', /^\/oauth2\/authorize\/?$/],
]);

/** The API path prefix every OAuth route lives under. */
const OAUTH_PATH = '/api/auth/oauth/';

/** The schemes the shell hands to the operating system. */
const EXTERNAL_SCHEMES: ReadonlySet<string> = new Set([
  'http:',
  'https:',
  'mailto:',
]);

/** Parses a URL, or returns null when it does not parse. */
export const parseUrl = (value: string): URL | null => {
  try {
    return new URL(value);
  } catch {
    return null;
  }
};

/** Whether a URL is on the web app's origin. */
export const isAppUrl = (value: string, env: Environment): boolean =>
  parseUrl(value)?.origin === env.appOrigin;

/** Whether a URL is on the API's origin. */
export const isApiUrl = (value: string, env: Environment): boolean =>
  parseUrl(value)?.origin === env.apiOrigin;

/** Whether a URL starts or finishes an OAuth sign-in on the API. */
export const isOAuthRoute = (value: string, env: Environment): boolean => {
  const url = parseUrl(value);
  return (
    url !== null &&
    url.origin === env.apiOrigin &&
    url.pathname.startsWith(OAUTH_PATH)
  );
};

/** Whether a URL is on an OAuth provider's host, over https. */
export const isOAuthProviderUrl = (value: string): boolean => {
  const url = parseUrl(value);
  return url !== null && url.protocol === 'https:' && OAUTH_HOSTS.has(url.host);
};

/**
 * Whether a URL is the provider page that starts an integration install or
 * link: an https page on a known provider path carrying a signed `state`.
 */
export const isIntegrationStart = (value: string): boolean => {
  const url = parseUrl(value);
  if (url === null || url.protocol !== 'https:') return false;
  const path = INTEGRATION_STARTS.get(url.host);
  return (
    path !== undefined &&
    path.test(url.pathname) &&
    (url.searchParams.get('state') ?? '') !== ''
  );
};

/** Whether a URL is on an integration provider's host, over https. */
export const isIntegrationProviderUrl = (value: string): boolean => {
  const url = parseUrl(value);
  return (
    url !== null &&
    url.protocol === 'https:' &&
    (INTEGRATION_HOSTS.has(url.host) ||
      url.host.endsWith(SLACK_WORKSPACE_SUFFIX))
  );
};

/** What the shell does with a navigation the page asked for. */
export type NavigationDecision = 'allow' | 'external' | 'block';

/**
 * Decides a top-level navigation. The app and API origins always load in the
 * window, as does a page that starts an integration install or link. A
 * provider host loads only during a provider flow, any other web or mail link
 * goes to the default browser, and everything else is dropped.
 *
 * @param value - The URL the window is about to load.
 * @param env - The environment the shell loads.
 * @param inProviderFlow - Whether a sign-in or install flow is open.
 * @returns Whether to load the URL, open it externally, or drop it.
 */
export const decideNavigation = (
  value: string,
  env: Environment,
  inProviderFlow: boolean
): NavigationDecision => {
  if (isAppUrl(value, env) || isApiUrl(value, env)) return 'allow';
  if (isIntegrationStart(value)) return 'allow';
  if (
    inProviderFlow &&
    (isOAuthProviderUrl(value) || isIntegrationProviderUrl(value))
  ) {
    return 'allow';
  }
  return isExternalUrl(value) ? 'external' : 'block';
};

/** Whether a URL is one the operating system should open. */
export const isExternalUrl = (value: string): boolean => {
  const url = parseUrl(value);
  return url !== null && EXTERNAL_SCHEMES.has(url.protocol);
};

/**
 * Whether a provider flow is open after the window moves to `value`. It opens
 * on the API's OAuth routes and on an integration's start page, and closes on
 * the app origin, so a provider page reached any other way opens in the
 * default browser.
 *
 * @param value - The URL the window just allowed.
 * @param env - The environment the shell loads.
 * @param inProviderFlow - Whether a provider flow was open before.
 * @returns Whether a provider flow is open now.
 */
export const nextProviderFlow = (
  value: string,
  env: Environment,
  inProviderFlow: boolean
): boolean => {
  if (isOAuthRoute(value, env) || isIntegrationStart(value)) return true;
  if (isAppUrl(value, env)) return false;
  return inProviderFlow;
};

/** Whether a path is a same-origin app path, not a protocol-relative URL. */
export const isAppPath = (path: string): boolean =>
  path.startsWith('/') && !path.startsWith('//') && !path.includes('\\');

/**
 * Turns a deep link into an app URL. `standupless://w/acme/issue/ENG-1` and
 * `https://standupless.dev/w/acme/issue/ENG-1` both open
 * `/w/acme/issue/ENG-1`. Anything else is null.
 */
export const deepLinkToAppUrl = (
  value: string,
  env: Environment
): string | null => {
  const url = parseUrl(value);
  if (url === null || isHandoffCallback(value, env)) return null;
  if (url.protocol === `${env.scheme}:`) {
    const rest = value.slice(`${env.scheme}:`.length).replace(/^\/+/, '');
    const path = `/${rest}`;
    if (!isAppPath(path)) return null;
    const target = parseUrl(`${env.appOrigin}${path}`);
    return target !== null && target.origin === env.appOrigin
      ? target.toString()
      : null;
  }
  return url.origin === env.appOrigin ? url.toString() : null;
};

/**
 * Whether a deep link is a browser sign-in handoff callback,
 * `<scheme>://auth/handoff?code=...`. These never become app URLs: the main
 * process redeems the code, so it never reaches the page's address bar.
 */
export const isHandoffCallback = (value: string, env: Environment): boolean => {
  const url = parseUrl(value);
  return (
    url !== null &&
    url.protocol === `${env.scheme}:` &&
    url.hostname === 'auth' &&
    url.pathname === '/handoff'
  );
};

/** Picks the first handoff callback out of a command line, or null. */
export const handoffCallbackFromArgv = (
  argv: readonly string[],
  env: Environment
): string | null => argv.find((arg) => isHandoffCallback(arg, env)) ?? null;

/** Picks the first deep link out of a command line, for the second instance. */
export const deepLinkFromArgv = (
  argv: readonly string[],
  env: Environment
): string | null => {
  for (const arg of argv) {
    const target = deepLinkToAppUrl(arg, env);
    if (target !== null) return target;
  }
  return null;
};
