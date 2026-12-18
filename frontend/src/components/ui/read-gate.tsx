/**
 * Draws a read's three states apart: a placeholder sized like the content
 * while it is pending, a loud error with a retry when it failed, and the
 * content once it has loaded, so an empty-value label or an empty state is
 * never shown for data that has not arrived.
 *
 * The placeholder holds its space from the first render but stays invisible
 * for the first {@link PENDING_DELAY_MS}, so a fast read shows no flash and
 * the layout never moves.
 */

import type React from 'react';
import type { ReactNode } from 'react';
import { cn } from '@webbpulse/ui';
import {
  PENDING_DELAY_MS,
  useDelayedPending,
} from '../../hooks/useDelayedPending';
import type { ReadStatus } from '../../lib/readState';
import LoadError from './load-error';

/** Props for ReadGate. */
export interface ReadGateProps {
  /** Where the read stands, and how to run it again. */
  read: { status: ReadStatus; retry: () => void };
  /** The placeholder, sized like the content and carrying its own label. */
  placeholder: ReactNode;
  /** The sentence the error state reads. */
  errorMessage: string;
  /** The content, drawn only once the read has loaded. */
  children: ReactNode;
  /** How long to hold the placeholder invisible. */
  delayMs?: number;
}

/**
 * The content, its placeholder or its error, by the read's state.
 *
 * @param props - The read, the placeholder, the error sentence and the content.
 * @returns What the read's state calls for.
 */
export const ReadGate: React.FC<ReadGateProps> = ({
  read,
  placeholder,
  errorMessage,
  children,
  delayMs = PENDING_DELAY_MS,
}) => {
  const pending = read.status === 'pending';
  const shown = useDelayedPending(pending, delayMs);
  if (read.status === 'error') {
    return <LoadError message={errorMessage} onRetry={read.retry} />;
  }
  if (pending) {
    return (
      <div
        data-pending={shown ? 'shown' : 'held'}
        className={cn(!shown && 'invisible')}
      >
        {placeholder}
      </div>
    );
  }
  return <>{children}</>;
};

export default ReadGate;
