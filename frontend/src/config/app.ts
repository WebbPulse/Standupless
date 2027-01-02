/**
 * Runtime app configuration read from the Vite environment.
 */

import { loadAppConfig, type AppConfig } from '@webbpulse/config';

/** The production API origin, which the CLI targets with no flag. */
export const PRODUCTION_API_URL = 'https://api.standupless.dev';

/** The staging API origin, which the CLI targets with `--env staging`. */
export const STAGING_API_URL = 'https://api.staging.standupless.dev';

/**
 * Loads and validates the configuration for an environment bag. Exported apart
 * from the singleton so tests can pass a synthetic bag. `VITE_BACKEND` is not
 * read here: the dev server proxies `/api` to the backend it names, so the
 * browser keeps the relative base and never needs a deployed API's CORS.
 */
export const loadStanduplessConfig = (env: ImportMetaEnv): AppConfig =>
  loadAppConfig(env, {
    apiBaseUrlAliases: ['VITE_API_URL'],
    assumeHttps: true,
    defaultApiBaseUrl: '/api',
    defaultAppName: 'Standupless',
    apiPathPrefix: '/api',
  });

/** The resolved configuration this bundle holds for its lifetime. */
export const appConfig: AppConfig = loadStanduplessConfig(import.meta.env);

/**
 * Reads the base the bearer data client calls. A same-origin path such as
 * `/api`, served through the site's own CloudFront distribution, or an
 * `https://` URL is taken with any trailing slash trimmed; anything else,
 * blank included, answers the fallback.
 *
 * @param value - The raw `VITE_DATA_API_URL` value.
 * @param fallback - The base to use when the value is unset or invalid.
 * @returns The data API base URL.
 */
export const parseDataApiBaseUrl = (
  value: unknown,
  fallback: string
): string => {
  if (typeof value !== 'string') return fallback;
  const raw = value.trim().replace(/\/+$/, '');
  if (/^\/[A-Za-z0-9._~/-]+$/.test(raw) && !raw.startsWith('//')) return raw;
  if (/^https:\/\/[^\s?#/]+(\/[^\s?#]*)?$/i.test(raw)) return raw;
  return fallback;
};

/**
 * The base the bearer data client calls. Identity calls stay on
 * `appConfig.apiBaseUrl`, the API host, because the refresh cookie and the
 * OAuth callback are bound to that host.
 */
export const dataApiBaseUrl: string = parseDataApiBaseUrl(
  import.meta.env['VITE_DATA_API_URL'],
  appConfig.apiBaseUrl
);

/**
 * Parses the desktop handoff schemes from a comma separated or JSON array
 * value, dropping blanks. Unset or blank is an empty list, which leaves the
 * browser to desktop sign-in handoff off.
 */
export const parseDesktopHandoffSchemes = (value: unknown): string[] => {
  if (typeof value !== 'string' || value.trim() === '') return [];
  const raw = value.trim();
  let entries: unknown[] = raw.split(',');
  if (raw.startsWith('[')) {
    try {
      const parsed: unknown = JSON.parse(raw);
      entries = Array.isArray(parsed) ? parsed : [];
    } catch {
      entries = [];
    }
  }
  return entries
    .filter((entry): entry is string => typeof entry === 'string')
    .map((entry) => entry.trim().toLowerCase())
    .filter((entry) => entry !== '');
};

/** The custom URL schemes this build may hand a desktop sign-in to. */
export const desktopHandoffSchemes: readonly string[] =
  parseDesktopHandoffSchemes(import.meta.env['VITE_DESKTOP_HANDOFF_SCHEMES']);

/**
 * Reads the change socket URL. Only a `wss://` URL, or `ws://` for a local
 * stack, is taken; anything else answers empty, which leaves the build on
 * polling alone.
 */
export const parseRealtimeUrl = (value: unknown): string => {
  if (typeof value !== 'string') return '';
  const raw = value.trim().replace(/\/+$/, '');
  return /^wss?:\/\/[^\s?#]+$/i.test(raw) ? raw : '';
};

/** The change socket this build connects to, or empty for none. */
export const realtimeUrl: string = parseRealtimeUrl(
  import.meta.env['VITE_REALTIME_URL']
);

/**
 * Whether this build shows the Free and Pro plans. The frontend deploy sets it
 * from `billing_pro_enabled` in the environment's tfvars, the same switch the
 * checkout follows, so only the exact word `true` turns it on.
 *
 * @param value - The raw `VITE_BILLING_PRO_ENABLED` value.
 * @returns True when Pro is on sale.
 */
export const parseBillingProEnabled = (value: unknown): boolean =>
  value === 'true';

/** Whether Pro is on sale in the environment this bundle was built for. */
export const billingProEnabled: boolean = parseBillingProEnabled(
  import.meta.env['VITE_BILLING_PRO_ENABLED']
);
