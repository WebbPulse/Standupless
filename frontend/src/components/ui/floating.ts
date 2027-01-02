/**
 * Where menus, popovers and dialogs are drawn. Each renders in a portal, so a
 * stacking context or a clipped box around its trigger can never cover it.
 * Inside a dialog a menu or popover stays in that dialog's own element, which
 * keeps the dialog's focus trap, its outside press and its `aria-modal` scope
 * true for it. Everything else goes to the end of the body.
 */

import type React from 'react';
import { useCallback, useLayoutEffect, useState } from 'react';

/** The attribute on an anchor that names the floating panel it owns. */
export const FLOATING_OWNER = 'data-floating-owner';

/** What can hold a floating panel: the nearest dialog, else the body. */
const containerOf = (anchor: HTMLElement | null): HTMLElement =>
  anchor?.closest<HTMLElement>('[role="dialog"]') ?? document.body;

/** The topmost open modal dialog, else the body, for a panel with no anchor. */
export const topmostContainer = (): HTMLElement =>
  Array.from(document.querySelectorAll<HTMLElement>('[aria-modal="true"]')).at(
    -1
  ) ?? document.body;

/**
 * Finds the element a floating panel is portalled into. Call `resolve` from the
 * handler that opens the panel, so it draws on the first render; a panel opened
 * any other way is resolved before the browser paints.
 *
 * @param open - Whether the panel is open.
 * @param anchor - The element the panel belongs to.
 * @returns The container, null until it is known, and the resolver.
 */
export const useFloatingContainer = (
  open: boolean,
  anchor: React.RefObject<HTMLElement | null>
): { container: HTMLElement | null; resolve: () => void } => {
  const [container, setContainer] = useState<HTMLElement | null>(null);
  const resolve = useCallback((): void => {
    setContainer(containerOf(anchor.current));
  }, [anchor]);
  useLayoutEffect(() => {
    if (open) resolve();
  }, [open, resolve]);
  return { container, resolve };
};

/**
 * Whether an element holds a target, counting the panels its anchors have
 * portalled elsewhere. A focus or press handler uses it in place of `contains`.
 *
 * @param element - The element that may hold the target.
 * @param target - The node that was pressed or is taking focus.
 * @returns True when the target is inside, directly or through a panel.
 */
export const containsFloating = (
  element: Element,
  target: EventTarget | null
): boolean => {
  let node = target instanceof Node ? target : null;
  while (node !== null) {
    if (element.contains(node)) return true;
    const start: Element | null =
      node instanceof Element ? node : node.parentElement;
    const panel: Element | null =
      start?.closest('[data-floating-panel]') ?? null;
    if (panel === null) return false;
    node = document.querySelector(`[${FLOATING_OWNER}="${panel.id}"]`);
  }
  return false;
};
