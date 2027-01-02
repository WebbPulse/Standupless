/**
 * Placeholder shapes a list draws while its first read is in flight, so the
 * page settles into its final layout instead of collapsing around a spinner
 * and jumping when the rows land.
 */

import type React from 'react';
import { cn, Skeleton as SkeletonSlot } from '@webbpulse/ui';

/** Props for Skeleton: the shape to hold, through the usual class list. */
export interface SkeletonProps {
  className?: string;
}

/**
 * One pulsing bar. Decorative on its own, so it is hidden from assistive
 * technology and the surrounding container carries the spoken label.
 */
export const Skeleton: React.FC<SkeletonProps> = ({ className = '' }) => (
  <SkeletonSlot
    className={cn('block animate-pulse rounded-sm bg-raised', className)}
  />
);

/**
 * One pulsing bar for the sidebar's darker ground, where Skeleton's own colour
 * all but disappears in the light theme.
 */
export const SidebarSkeleton: React.FC<SkeletonProps> = ({
  className = '',
}) => (
  <SkeletonSlot
    className={cn('block animate-pulse rounded-sm bg-line-strong', className)}
  />
);

/** Props for SkeletonRows: how many rows to draw and what to call the wait. */
export interface SkeletonRowsProps {
  /** How many placeholder rows to draw. */
  count?: number;
  /** What a screen reader says while these stand in for the rows. */
  label?: string;
  className?: string;
}

/** How many rows fill a list's first screen without overrunning it. */
const DEFAULT_ROWS = 8;

/** The widths the title bar cycles through, so the rows do not read as a grid. */
const TITLE_WIDTHS = ['w-1/3', 'w-1/2', 'w-2/5', 'w-3/5'];

/**
 * A run of placeholder rows at the list row height, matching the leading
 * glyphs, the key, the title and the trailing meta of a real row.
 */
export const SkeletonRows: React.FC<SkeletonRowsProps> = ({
  count = DEFAULT_ROWS,
  label = 'Loading',
  className = '',
}) => (
  <div role="status" aria-busy="true" aria-label={label} className={className}>
    {Array.from({ length: count }, (_, index) => (
      <div
        key={index}
        className="flex h-row items-center gap-2.5 border-b border-line px-4 lg:px-6"
      >
        <Skeleton className="h-3.5 w-3.5 shrink-0 rounded-full" />
        <Skeleton className="h-3 w-12 shrink-0 sm:w-16" />
        <Skeleton className="h-3.5 w-3.5 shrink-0 rounded-full" />
        <Skeleton
          className={cn('h-3', TITLE_WIDTHS[index % TITLE_WIDTHS.length])}
        />
        <span className="ml-auto flex shrink-0 items-center gap-2">
          <Skeleton className="hidden h-3 w-10 sm:block" />
          <Skeleton className="h-5 w-5 rounded-full" />
        </span>
      </div>
    ))}
    <span className="sr-only">{label}</span>
  </div>
);

/**
 * The height of one row of page toolbar controls: a small button on a mouse,
 * a touch target under a coarse pointer. A toolbar row and its placeholder
 * both hold it, so the row keeps its height when the controls arrive.
 */
export const TOOLBAR_ROW_HEIGHT = 'min-h-7 pointer-coarse:min-h-11';

/**
 * The height of the row of filter chips under a page's controls. The chips and
 * their placeholder both hold it.
 */
export const FILTER_ROW_HEIGHT = 'min-h-7';

/** Props for SkeletonToolbar: what to call the wait. */
export interface SkeletonToolbarProps {
  /** What a screen reader says while this stands in for the controls. */
  label?: string;
  /** True to hold a row for the filter chips the page is about to draw. */
  filterRow?: boolean;
}

/**
 * A row of placeholder controls at the toolbar row height, standing in for a
 * page's tabs, filter and display controls until the page can draw them, so
 * the content under the page header never moves down when they land.
 */
export const SkeletonToolbar: React.FC<SkeletonToolbarProps> = ({
  label = 'Loading',
  filterRow = false,
}) => {
  const controls = (
    <div
      role="status"
      aria-busy="true"
      aria-label={label}
      data-toolbar-row=""
      className={cn('flex w-full items-center gap-2', TOOLBAR_ROW_HEIGHT)}
    >
      <Skeleton className="h-5 w-16" />
      <Skeleton className="h-5 w-14" />
      <Skeleton className="h-5 w-14" />
      <span className="flex-1" />
      <Skeleton className="h-5 w-5" />
      <Skeleton className="h-5 w-16" />
      <span className="sr-only">{label}</span>
    </div>
  );
  if (!filterRow) return controls;
  return (
    <div className="flex w-full min-w-0 flex-col gap-2">
      {controls}
      <div
        aria-hidden="true"
        data-filter-row=""
        className={cn('flex items-center gap-1.5', FILTER_ROW_HEIGHT)}
      >
        <Skeleton className="h-5 w-32" />
      </div>
    </div>
  );
};

export default Skeleton;
