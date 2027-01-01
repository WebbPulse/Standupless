/**
 * The workspace chrome as placeholder shapes, drawn on a direct load while the
 * session refresh and the workspace lookup run, so a returning person sees the
 * page's layout settle instead of a spinner giving way to it.
 *
 * It holds no data and makes no request: the only thing it reads is the
 * viewer's own sidebar width and collapsed choice, so it says nothing about a
 * workspace the session turns out not to reach.
 */

import type React from 'react';
import { cn } from '@webbpulse/ui';
import { useSidebarLayout } from '../../hooks/useSidebarLayout';
import { Skeleton } from '../ui/skeleton';

/** Props for WorkspaceSkeleton: what assistive technology announces. */
export interface WorkspaceSkeletonProps {
  label?: string;
}

/** The widths the sidebar's placeholder rows take, one each. */
const SIDEBAR_ROW_WIDTHS = ['w-2/5', 'w-1/2', 'w-1/3', 'w-3/5', 'w-3/4'];

/**
 * One placeholder bar on the sidebar's darker ground, where the shared
 * skeleton's colour all but disappears in the light theme.
 */
const SidebarBar: React.FC<{ className: string }> = ({ className }) => (
  <span
    aria-hidden="true"
    className={cn('block animate-pulse rounded-sm bg-line-strong', className)}
  />
);

/**
 * Covers the viewport with the sidebar column and an empty page panel at the
 * sizes the workspace frame gives them.
 */
const WorkspaceSkeleton: React.FC<WorkspaceSkeletonProps> = ({
  label = 'Loading',
}) => {
  const { collapsed, width } = useSidebarLayout();
  return (
    <div
      role="status"
      aria-live="polite"
      aria-busy="true"
      aria-label={label}
      data-testid="workspace-skeleton"
      className="screen-only fixed inset-0 flex overflow-clip bg-app pt-[var(--safe-area-inset-top,env(safe-area-inset-top,0px))]"
    >
      {!collapsed && (
        <div
          data-testid="workspace-skeleton-sidebar"
          className="hidden shrink-0 space-y-4 px-4 py-4 lg:block"
          style={{ width }}
        >
          <SidebarBar className="h-4 w-1/2" />
          {SIDEBAR_ROW_WIDTHS.map((rowWidth) => (
            <SidebarBar key={rowWidth} className={cn('h-3', rowWidth)} />
          ))}
        </div>
      )}
      <div
        className={cn(
          'flex min-w-0 flex-1 flex-col overflow-hidden bg-bg lg:my-2 lg:mr-2 lg:rounded-lg lg:border lg:border-line lg:shadow-xs',
          collapsed && 'lg:ml-2'
        )}
      >
        <div className="flex h-topbar shrink-0 items-center border-b border-line px-4 lg:px-6">
          <Skeleton className="h-3 w-32" />
        </div>
      </div>
    </div>
  );
};

export default WorkspaceSkeleton;
