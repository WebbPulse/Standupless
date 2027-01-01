/**
 * The mark on a page a mobile app opens in a browser sheet over itself, which
 * tells the page there that it must not sell anything.
 */

/** The query parameter a mobile app adds to the pages it opens in a sheet. */
export const APP_SHEET_PARAM = 'in-app';

/**
 * Marks a URL as opened by a mobile app.
 *
 * @param target - An app path or URL.
 * @returns The absolute URL with the mark added.
 */
export const markAppSheetUrl = (target: string): string => {
  const url = new URL(target, globalThis.location.origin);
  url.searchParams.set(APP_SHEET_PARAM, '1');
  return url.toString();
};
