/**
 * A floating panel anchored to a trigger, with no library behind it. The panel
 * is drawn in a portal, so nothing on the page can cover or clip it. Inside a
 * dialog the portal is that dialog's own element, which keeps the dialog's
 * focus trap and backdrop click working. It flips
 * above the trigger when there is no room below, closes on Escape (even after
 * focus has left the panel), on an outside press, on Tab and when the command
 * palette opens, and hands focus back to the trigger when it closes from the
 * keyboard. At phone widths the panel shows as a bottom sheet over a backdrop
 * that closes it on a tap.
 */

import type React from 'react';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { usePaletteControls } from '../../hooks/useCommandPalette';
import { cn } from '@webbpulse/ui';
import { UNPLACED, useAnchoredPlacement } from './anchoredPlacement';
import {
  FLOATING_OWNER,
  containsFloating,
  useFloatingContainer,
} from './floating';

/** What a trigger renderer receives to wire itself to the panel. */
export interface PopoverTriggerProps {
  onClick: () => void;
  onKeyDown: (event: React.KeyboardEvent) => void;
  'aria-haspopup': 'dialog';
  'aria-expanded': boolean;
  'aria-controls': string | undefined;
}

/** Props for Popover: the trigger, the panel content and how it lines up. */
export interface PopoverProps {
  /** Renders the control that opens the panel, given the props it needs. */
  trigger: (props: PopoverTriggerProps) => React.ReactNode;
  /** The panel content, or a renderer handed the close function. */
  children: React.ReactNode | ((close: () => void) => React.ReactNode);
  /** The name assistive technology announces for the panel. */
  label: string;
  /** Controlled open state. Leave unset to let the popover hold its own. */
  open?: boolean;
  /** Called whenever the popover asks to open or close. */
  onOpenChange?: (open: boolean) => void;
  /** Which edge of the trigger the panel lines up with. */
  align?: 'start' | 'end';
  /** Stretches the anchor to its container, for a full width trigger. */
  block?: boolean;
  className?: string;
  contentClassName?: string;
}

/** What Tab can land on inside the panel. */
const FOCUSABLE =
  'button:not([disabled]), input:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** A trigger and the floating panel it opens. */
export const Popover: React.FC<PopoverProps> = ({
  trigger,
  children,
  label,
  open: controlled,
  onOpenChange,
  align = 'start',
  block = false,
  className = '',
  contentClassName = '',
}) => {
  const [uncontrolled, setUncontrolled] = useState(false);
  const open = controlled ?? uncontrolled;
  const root = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const { container, resolve } = useFloatingContainer(open, root);
  const shown = open && container !== null;
  const paletteOpen = usePaletteControls()?.open ?? false;

  const setOpen = useCallback(
    (next: boolean): void => {
      if (controlled === undefined) setUncontrolled(next);
      onOpenChange?.(next);
    },
    [controlled, onOpenChange]
  );

  const close = useCallback(
    (restoreFocus = true): void => {
      setOpen(false);
      if (restoreFocus) {
        root.current
          ?.querySelector<HTMLElement>(
            'button, [tabindex]:not([tabindex="-1"])'
          )
          ?.focus();
      }
    },
    [setOpen]
  );

  useAnchoredPlacement(shown, root, panel, align);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent): void => {
      const anchor = root.current;
      if (anchor === null || containsFloating(anchor, event.target)) return;
      const modal =
        event.target instanceof Element
          ? event.target.closest('[aria-modal="true"]')
          : null;
      if (modal !== null && !modal.contains(anchor)) return;
      close(false);
    };
    document.addEventListener('mousedown', onPointer);
    return () => {
      document.removeEventListener('mousedown', onPointer);
    };
  }, [open, close]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      const focused = document.activeElement;
      if (panel.current?.contains(focused) === true) return;
      const modal = document.querySelector('[aria-modal="true"]');
      if (modal !== null && !modal.contains(root.current)) return;
      event.preventDefault();
      event.stopPropagation();
      close(
        focused === null ||
          focused === document.body ||
          (root.current !== null && containsFloating(root.current, focused))
      );
    };
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open, close]);

  useEffect(() => {
    if (open && paletteOpen) close(false);
  }, [open, paletteOpen, close]);

  const onPanelKeyDown = (event: React.KeyboardEvent): void => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
      return;
    }
    if (event.key !== 'Tab' || panel.current === null) return;
    const items = Array.from(
      panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)
    );
    const edge = event.shiftKey ? items[0] : items[items.length - 1];
    if (items.length === 0 || document.activeElement === edge) {
      event.preventDefault();
      close();
    }
  };

  const onTriggerKeyDown = (event: React.KeyboardEvent): void => {
    if (!open && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
      event.preventDefault();
      resolve();
      setOpen(true);
    }
  };

  return (
    <div
      ref={root}
      className={cn(block ? 'flex w-full' : 'inline-flex', className)}
      {...{ [FLOATING_OWNER]: panelId }}
    >
      {trigger({
        onClick: () => {
          resolve();
          setOpen(!open);
        },
        onKeyDown: onTriggerKeyDown,
        'aria-haspopup': 'dialog',
        'aria-expanded': open,
        'aria-controls': open ? panelId : undefined,
      })}
      {shown &&
        createPortal(
          <>
            <div
              data-sheet-backdrop=""
              aria-hidden="true"
              onClick={() => {
                close(false);
              }}
            />
            <div
              ref={panel}
              id={panelId}
              role="dialog"
              aria-label={label}
              data-floating-panel=""
              data-sheet-panel=""
              onKeyDown={onPanelKeyDown}
              style={UNPLACED}
              className={cn(
                'fixed z-[60] min-w-56 rounded-md border border-line bg-overlay text-sm shadow-overlay',
                contentClassName
              )}
            >
              {typeof children === 'function'
                ? children(() => {
                    close();
                  })
                : children}
            </div>
          </>,
          container
        )}
    </div>
  );
};

export default Popover;
