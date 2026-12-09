/**
 * What assistive tech would announce from the page's live regions, for tests
 * that pin a one-time secret outside every one of them.
 */

/** Every selector that makes an element a live region. */
const LIVE_REGION_SELECTOR = '[role="status"], [role="alert"], [aria-live]';

/**
 * Reads the text and form values inside every live region in the document,
 * joined with newlines, so a secret in a read-only input is caught as well as
 * one in plain text.
 *
 * @returns The combined announceable content of the page's live regions.
 */
export const liveRegionContent = (): string =>
  [...document.querySelectorAll<HTMLElement>(LIVE_REGION_SELECTOR)]
    .flatMap((region) => [
      region.textContent,
      ...[...region.querySelectorAll('input, textarea')].map((field) =>
        field instanceof HTMLInputElement ||
        field instanceof HTMLTextAreaElement
          ? field.value
          : ''
      ),
    ])
    .join('\n');
