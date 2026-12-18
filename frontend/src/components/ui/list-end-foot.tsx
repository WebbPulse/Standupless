/**
 * The end of a cursor paged list: it asks for the next page once it comes
 * within reach of the viewport, holds a row-sized placeholder while the page
 * is read, offers a retry when the read fails, and says how many rows are
 * loaded, as "N+" while more remain. It reads nothing on its own after a
 * failure, so a broken page is not requested in a loop.
 */

import { useEffect, useRef } from 'react';
import type React from 'react';
import { formatCount } from '@webbpulse/api-client';
import { cn } from '@webbpulse/ui';
import { errorMessage } from '../../lib/errors';
import Button from './button';
import { Skeleton } from './skeleton';

/** How far below the viewport the foot starts the next read. */
export const LIST_END_REACH = '400px 0px';

/** Props for {@link ListEndFoot}. */
export interface ListEndFootProps {
  /** Whether another page exists to read. */
  hasMore: boolean;
  /** True while the next page is in flight. */
  isFetching: boolean;
  /** Why the last page failed, or null or undefined when it did not. */
  error: unknown;
  /** Reads the next page; also what Retry calls. */
  onLoadMore: () => void;
  /** How many rows are loaded, for the count. */
  loadedCount: number;
  /** The server's total, or null when it does not count this list. */
  total?: number | null;
  /** True when `total` is a floor rather than the exact count. */
  totalIsLowerBound?: boolean;
  /** What the rows are, plural, as in "50+ notifications". */
  noun: string;
  /** What one row is, for a count of exactly one; the plural minus its "s" when omitted. */
  nounOne?: string;
  /** Extra classes for the foot's container. */
  className?: string;
}

/**
 * Reads a list's next page as its end nears the viewport, and shows how many
 * rows are loaded. Draws only the count once the list has ended.
 */
export const ListEndFoot: React.FC<ListEndFootProps> = ({
  hasMore,
  isFetching,
  error,
  onLoadMore,
  loadedCount,
  total = null,
  totalIsLowerBound = false,
  noun,
  nounOne,
  className,
}) => {
  const sentinel = useRef<HTMLDivElement | null>(null);
  const failed = error !== null && error !== undefined;
  const wanted = hasMore && !isFetching && !failed;
  useEffect(() => {
    const node = sentinel.current;
    if (!wanted || node === null) return undefined;
    if (typeof IntersectionObserver === 'undefined') {
      onLoadMore();
      return undefined;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) onLoadMore();
      },
      { rootMargin: LIST_END_REACH }
    );
    observer.observe(node);
    return () => {
      observer.disconnect();
    };
  }, [wanted, onLoadMore, loadedCount]);

  const count = formatCount({ total, totalIsLowerBound, loadedCount, hasMore });
  const word = count === '1' ? (nounOne ?? noun.replace(/s$/, '')) : noun;
  return (
    <div
      ref={sentinel}
      data-list-end=""
      aria-busy={isFetching}
      className={cn('flex flex-col gap-2 px-4 py-2 lg:px-6', className)}
    >
      {isFetching && <Skeleton className="h-5 w-full" />}
      {failed && (
        <div
          role="alert"
          className="flex items-center gap-3 text-xs text-text-muted"
        >
          <span>{errorMessage(error, `Could not load more ${noun}.`)}</span>
          <Button variant="secondary" size="sm" onClick={onLoadMore}>
            Retry
          </Button>
        </div>
      )}
      <p className="text-center text-xs text-text-faint" aria-live="polite">
        {count} {word}
      </p>
    </div>
  );
};

export default ListEndFoot;
