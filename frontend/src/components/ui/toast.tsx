/**
 * The corner stack the notices in `lib/toast` render into. Any surface that
 * raises notices may mount one; only the first mounted instance draws, so a
 * page level Toaster and a later application level one never show a notice
 * twice. The drawing instance also binds Cmd or Ctrl, Alt and X, which
 * dismisses every notice.
 */

import type React from 'react';
import { useEffect, useId, useSyncExternalStore } from 'react';
import { LuX } from 'react-icons/lu';
import { Link } from 'react-router-dom';
import { useShortcut } from '../../hooks/useShortcuts';
import { cn } from '@webbpulse/ui';
import {
  currentToasts,
  dismissAllToasts,
  dismissToast,
  subscribeToasts,
} from '../../lib/toast';

/** The keys that dismiss every notice, Cmd Option X on a Mac. */
export const DISMISS_ALL_TOASTS_KEYS = 'mod+alt+x';

const owners: string[] = [];
const ownerListeners = new Set<() => void>();

/** Subscribes to changes in which Toaster instance draws. */
const subscribeOwners = (listener: () => void): (() => void) => {
  ownerListeners.add(listener);
  return () => {
    ownerListeners.delete(listener);
  };
};

/** Tells every instance the drawing instance may have changed. */
const emitOwners = (): void => {
  for (const listener of [...ownerListeners]) listener();
};

/** The id of the instance that draws, or null when none is mounted. */
const currentOwner = (): string | null => owners[0] ?? null;

/** A notice's button action, which dismisses the notice before it runs. */
const ToastButton: React.FC<{
  label: string;
  run: () => void;
  onDone: () => void;
}> = ({ label, run, onDone }) => (
  <button
    type="button"
    className="shrink-0 rounded-sm px-1 font-medium text-accent hover:underline"
    onClick={() => {
      onDone();
      run();
    }}
  >
    {label}
  </button>
);

/** The stack of notices, drawn in the bottom right corner. */
export const Toaster: React.FC = () => {
  const id = useId();
  const toasts = useSyncExternalStore(subscribeToasts, currentToasts);
  const owner = useSyncExternalStore(subscribeOwners, currentOwner);

  useEffect(() => {
    owners.push(id);
    emitOwners();
    return () => {
      const index = owners.indexOf(id);
      if (index >= 0) owners.splice(index, 1);
      emitOwners();
    };
  }, [id]);

  useShortcut({
    keys: DISMISS_ALL_TOASTS_KEYS,
    label: 'Dismiss all toasts',
    group: 'General',
    enabled: owner === id,
    handler: (event) => {
      if (event?.isComposing === true) return;
      dismissAllToasts();
    },
  });

  if (owner !== id) return null;

  return (
    <div className="screen-only pointer-events-none fixed right-4 bottom-4 z-[70] flex w-80 max-w-[calc(100vw-2rem)] flex-col gap-2">
      {toasts.map((toast) => (
        <div
          key={toast.id}
          role={toast.tone === 'error' ? 'alert' : 'status'}
          className={cn(
            'pointer-events-auto flex items-start gap-2 rounded-md border bg-overlay px-3 py-2 text-sm shadow-overlay',
            toast.tone === 'error' ? 'border-danger/40' : 'border-line'
          )}
        >
          <span
            aria-hidden="true"
            className={cn(
              'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full',
              toast.tone === 'error' ? 'bg-danger' : 'bg-accent'
            )}
          />
          <p className="min-w-0 flex-1 text-text">{toast.message}</p>
          {toast.action !== undefined && 'to' in toast.action && (
            <Link
              to={toast.action.to}
              className="shrink-0 rounded-sm px-1 font-medium text-accent hover:underline"
              onClick={() => {
                dismissToast(toast.id);
              }}
            >
              {toast.action.label}
            </Link>
          )}
          {toast.action !== undefined && 'run' in toast.action && (
            <ToastButton
              label={toast.action.label}
              run={toast.action.run}
              onDone={() => {
                dismissToast(toast.id);
              }}
            />
          )}
          <button
            type="button"
            aria-label="Dismiss"
            className="-mr-1 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-sm text-text-faint hover:bg-raised hover:text-text"
            onClick={() => {
              dismissToast(toast.id);
            }}
          >
            <LuX aria-hidden="true" className="h-3 w-3" />
          </button>
        </div>
      ))}
    </div>
  );
};

export default Toaster;
