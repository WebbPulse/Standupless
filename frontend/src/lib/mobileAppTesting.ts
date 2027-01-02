/** Test helpers that put the page inside the iOS or Android app and back. */

import { MOBILE_USER_AGENT_MARKER } from './shell';

/** Makes the page read as the mobile app, through its user agent marker. */
export const enterMobileApp = (): void => {
  Object.defineProperty(navigator, 'userAgent', {
    configurable: true,
    value: `Mozilla/5.0 ${MOBILE_USER_AGENT_MARKER}production`,
  });
};

/** Puts the browser's own user agent back. */
export const leaveMobileApp = (): void => {
  Reflect.deleteProperty(navigator, 'userAgent');
};

/** Words that sell a plan or send someone to where one is sold. */
const SELLING =
  /upgrad|view plans|pricing|checkout|manage billing|per seat per month|\$\s?\d|(?:business|standard|pro) plan|on sale|stripe/i;

/** What in the page sells a plan: its text, and any link to a place that does. */
export const sellingContent = (root: HTMLElement): string[] => {
  const links = [...root.querySelectorAll('a')]
    .map((link) => link.getAttribute('href') ?? '')
    .filter((href) => /pricing|settings\/billing|stripe/.test(href));
  const text = root.textContent ?? '';
  const words = SELLING.exec(text);
  return words === null ? links : [...links, words[0]];
};
