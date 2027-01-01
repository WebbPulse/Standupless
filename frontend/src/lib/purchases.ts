/**
 * The one check every billing surface asks before it shows a price, an upgrade,
 * Checkout, the billing portal or a link to any of them.
 *
 * The iOS and Android apps sell nothing and point nowhere that does: App Store
 * guideline 3.1.1 keeps other purchase mechanisms out of an app, and 3.1.3
 * keeps an app from encouraging people to buy another way. The pages an app
 * opens in a browser sheet over itself, such as sign in and the terms, follow
 * the same rule, so the app marks the address and the mark holds for that tab.
 * The web and the desktop app are unaffected.
 */

import { useSyncExternalStore } from 'react';
import { isMobileApp } from './shell';

/** The query parameter a mobile app adds to the pages it opens in a sheet. */
export const APP_SHEET_PARAM = 'in-app';

/** Where a tab remembers that a mobile app opened it. */
const APP_SHEET_STORAGE_KEY = 'standupless.app-sheet';

/** Marks a URL as opened by a mobile app, so the page there sells nothing. */
export const markAppSheetUrl = (target: string): string => {
  const url = new URL(target, globalThis.location.origin);
  url.searchParams.set(APP_SHEET_PARAM, '1');
  return url.toString();
};

/** Whether the tab was marked earlier, false where storage is unavailable. */
const rememberedAppSheet = (): boolean => {
  try {
    return globalThis.sessionStorage.getItem(APP_SHEET_STORAGE_KEY) !== null;
  } catch {
    return false;
  }
};

/** Remembers the mark for the rest of the tab, where storage allows it. */
const rememberAppSheet = (): void => {
  try {
    globalThis.sessionStorage.setItem(APP_SHEET_STORAGE_KEY, '1');
  } catch {
    return;
  }
};

let openedByApp = false;

/** Reads the mark off the address, so it outlives the first navigation. */
export const noteAppSheet = (): void => {
  if (typeof location === 'undefined') return;
  if (!new URLSearchParams(location.search).has(APP_SHEET_PARAM)) return;
  openedByApp = true;
  rememberAppSheet();
};

noteAppSheet();

/** Whether this page may show a price or any way to buy a plan. */
export const purchasesOffered = (): boolean =>
  !isMobileApp() && !openedByApp && !rememberedAppSheet();

/** The answer never changes while a page is open, so nothing is watched. */
const subscribeNever = (): (() => void) => () => undefined;

/** Prerendered pages are the web's, so they render as it does until hydrated. */
const offeredOnServer = (): boolean => true;

/** `purchasesOffered` for a component, safe on the prerendered pages. */
export const usePurchasesOffered = (): boolean =>
  useSyncExternalStore(subscribeNever, purchasesOffered, offeredOnServer);
