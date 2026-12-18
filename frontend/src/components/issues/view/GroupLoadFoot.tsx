/**
 * The foot of a status group read one page at a time: it asks for the group's
 * next page once it comes within reach of the viewport, holds a row-sized
 * placeholder while the page is read, and offers a retry when the read fails.
 * A closed group that has not been read yet is asked for only here, so Done
 * and Canceled cost nothing until they are opened or scrolled to.
 */

import type React from 'react';
import { useListEndTrigger } from '@webbpulse/api-client/react';
import type { StatusGroupLoad } from '../../../lib/statusGroupLoading';
import { errorMessage } from '../../../lib/errors';
import Button from '../../ui/button';
import { LIST_END_REACH } from '../../ui/list-end-foot';
import { Skeleton } from '../../ui/skeleton';

/** Props for {@link GroupLoadFoot}. */
export interface GroupLoadFootProps {
  /** The group's paging. */
  load: StatusGroupLoad;
  /** The group's name, for the retry's label. */
  label: string;
}

/**
 * Reads a status group's next page as its foot nears the viewport. Draws
 * nothing once the group has ended.
 */
export const GroupLoadFoot: React.FC<GroupLoadFootProps> = ({
  load,
  label,
}) => {
  const { hasMore, isFetching, error, fetchNext } = load;
  const failed = error !== null;
  const trigger = useListEndTrigger({
    hasMore: hasMore && !failed,
    loading: isFetching,
    onLoadMore: fetchNext,
    rootMargin: LIST_END_REACH,
  });

  if (!hasMore) return null;
  if (failed) {
    return (
      <div
        role="alert"
        className="flex items-center gap-3 px-4 py-2 text-xs text-text-muted lg:px-6"
      >
        <span>{errorMessage(error, `Could not load more of ${label}.`)}</span>
        <Button variant="secondary" size="sm" onClick={fetchNext}>
          Retry
        </Button>
      </div>
    );
  }
  return (
    <div
      ref={trigger.ref}
      data-group-foot=""
      aria-busy={isFetching}
      className="px-4 py-2 lg:px-6"
    >
      {isFetching && <Skeleton className="h-5 w-full" />}
    </div>
  );
};

export default GroupLoadFoot;
