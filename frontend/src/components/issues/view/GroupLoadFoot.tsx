/**
 * The foot of a status group read one page at a time: it asks for the group's
 * next page once it comes within reach of the viewport, holds a row-sized
 * placeholder while the page is read, and offers a retry when the read fails.
 * A closed group that has not been read yet is asked for only here, so Done
 * and Canceled cost nothing until they are opened or scrolled to. A foot
 * that reserves rows stands as tall as the rows still to read, so the group
 * keeps its full height while its pages land, and any other foot stands at one
 * height whether or not a page is being read, so nothing below it moves.
 */

import type React from 'react';
import type { CSSProperties } from 'react';
import { useListEndTrigger } from '@webbpulse/api-client/react';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import { errorMessage } from '../../../lib/errors';
import Button from '../../ui/button';
import { LIST_END_REACH } from '../../ui/list-end-foot';
import { Skeleton } from '../../ui/skeleton';
import { reservedRowsStyle } from './reservedRows';

/** Props for {@link GroupLoadFoot}. */
export interface GroupLoadFootProps {
  /** The group's paging. */
  load: StatusGroupLoad;
  /** The group's name, for the retry's label. */
  label: string;
  /** How many rows still to read the foot holds space for; none by default. */
  reserve?: number | undefined;
  /** How the reserved space is drawn; as list rows by default. */
  reserveStyle?: CSSProperties | undefined;
  /**
   * False where another foot offers the retry for the same read, as a group
   * of a list read as one query does; true by default.
   */
  retries?: boolean | undefined;
  /**
   * True for a foot that asks for pages without a placeholder, where the rows
   * they bring belong to no group on screen; false by default.
   */
  quiet?: boolean | undefined;
}

/**
 * Reads a status group's next page as its foot nears the viewport. Draws
 * nothing once the group has ended.
 */
export const GroupLoadFoot: React.FC<GroupLoadFootProps> = ({
  load,
  label,
  reserve = 0,
  reserveStyle = reservedRowsStyle(reserve),
  retries = true,
  quiet = false,
}) => {
  const { hasMore, isFetching, loadedCount, error, fetchNext } = load;
  const failed = error !== null;
  const trigger = useListEndTrigger({
    hasMore: hasMore && !failed,
    loading: isFetching,
    pageCount: loadedCount,
    onLoadMore: fetchNext,
    rootMargin: LIST_END_REACH,
  });

  if (!hasMore) return null;
  if (failed && retries) {
    return (
      <div
        role="alert"
        className="flex items-start gap-3 px-4 py-2 text-xs text-text-muted lg:px-6"
        style={reserve > 0 ? reserveStyle : undefined}
      >
        <span>{errorMessage(error, `Could not load more of ${label}.`)}</span>
        <Button variant="secondary" size="sm" onClick={fetchNext}>
          Retry
        </Button>
      </div>
    );
  }
  if (reserve > 0) {
    return (
      <div
        ref={trigger.ref}
        data-group-foot=""
        data-reserved-rows={reserve}
        aria-busy={isFetching}
        style={reserveStyle}
      />
    );
  }
  return (
    <div
      ref={trigger.ref}
      data-group-foot=""
      aria-busy={isFetching}
      className={quiet ? 'h-px' : 'h-9 px-4 py-2 lg:px-6'}
    >
      {isFetching && !quiet && <Skeleton className="h-5 w-full" />}
    </div>
  );
};

export default GroupLoadFoot;
