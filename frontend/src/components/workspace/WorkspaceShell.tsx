/**
 * What every page under `/w/:slug` renders: the page bar, the page body and
 * the peek pane, or the resolving, error and not-found states the slug lookup
 * can land in. The sidebar around it belongs to {@link WorkspaceFrame}, which
 * the workspace layout keeps mounted above the routes, so a page swapping one
 * shell for another never draws the sidebar again. A shell with no frame above
 * it brings its own.
 *
 * The command palette, the shortcut layer and the dialogs that outlive a page
 * live in {@link WorkspaceLayout}. The shell renders the peek pane's frame
 * beside the page, because the pane shares the page's row. Only the page body
 * scrolls. The page bar and the peek pane are screen only, so a printed page
 * is the page body alone.
 */

import type React from 'react';
import type { ReactNode } from 'react';
import { LuChevronLeft, LuMenu, LuPanelLeftOpen } from 'react-icons/lu';
import { useDesktopTabTitle } from '../../hooks/useDesktopTabTitle';
import { useWorkspace } from '../../hooks/useWorkspace';
import { useWorkspaceFrame } from '../../hooks/useWorkspaceFrame';
import { cn } from '@webbpulse/ui';
import { errorMessage } from '../../lib/errors';
import WorkspaceSkeleton from '../layout/WorkspaceSkeleton';
import { ErrorAlert } from '../ui/alert';
import { IconButton } from '../ui/button';
import TextLink from '../ui/link';
import PageHeader from '../ui/page-header';
import { PeekPane } from './PeekPane';
import WorkspaceFrame from './WorkspaceFrame';

/** Props for WorkspaceShell: the page bar contents and the body to frame. */
export interface WorkspaceShellProps {
  children: ReactNode;
  /** The page title. Falls back to the workspace name. */
  title?: ReactNode;
  /**
   * The page as plain text, for the desktop app's tab. Falls back to the title
   * when that is text, and to the workspace name when there is no title.
   */
  tabTitle?: string;
  /** A control right after the title, such as the favorite star. */
  titleAccessory?: ReactNode;
  /** Buttons on the right of the title. */
  actions?: ReactNode;
  /** A second row under the title, for filters and view switches. */
  toolbar?: ReactNode;
  /** Something before the title, such as a breadcrumb. */
  leading?: ReactNode;
  /** Lets the body run edge to edge and manage its own scrolling. */
  flush?: boolean;
}

/**
 * The body of the page column, padded unless the page asks for the edges. It
 * is positioned so absolutely positioned content inside it, such as a visually
 * hidden label, scrolls with the page instead of overflowing the shell.
 */
const Body: React.FC<{ flush: boolean; children: ReactNode }> = ({
  flush,
  children,
}) => (
  <div
    className={cn(
      'relative min-h-0 flex-1',
      flush
        ? 'flex flex-col overflow-hidden'
        : 'overflow-y-auto px-4 py-4 lg:px-6'
    )}
  >
    {children}
  </div>
);

/**
 * The page bar's navigation buttons: the phone's way to the drawer or the
 * settings list, and the desktop's way back to a collapsed sidebar.
 */
const FrameButtons: React.FC = () => {
  const frame = useWorkspaceFrame();
  if (frame === null) return null;
  return (
    <>
      <IconButton
        label={frame.inSettings ? 'All settings' : 'Open navigation'}
        size="sm"
        className="lg:hidden"
        onClick={frame.openDrawer}
      >
        {frame.inSettings ? (
          <LuChevronLeft className="h-4 w-4" />
        ) : (
          <LuMenu className="h-4 w-4" />
        )}
      </IconButton>
      {frame.collapsed && (
        <IconButton
          label="Expand sidebar"
          size="sm"
          className="hidden lg:inline-flex"
          onClick={frame.expand}
        >
          <LuPanelLeftOpen className="h-4 w-4" />
        </IconButton>
      )}
    </>
  );
};

/**
 * Renders the page in the frame's panel, or the placeholder chrome, error and
 * not-found states in its place while the slug is being resolved.
 */
const ShellPage: React.FC<WorkspaceShellProps> = ({
  children,
  title,
  tabTitle,
  titleAccessory,
  actions,
  toolbar,
  leading,
  flush = false,
}) => {
  const { workspace, isLoading, notFound, error } = useWorkspace();
  const textTitle = typeof title === 'string' ? title : undefined;
  useDesktopTabTitle(
    tabTitle ?? textTitle ?? (title === undefined ? workspace?.name : undefined)
  );

  if (isLoading) {
    return <WorkspaceSkeleton label="Loading workspace" />;
  }

  if (error !== null && workspace === null) {
    return (
      <main className="mx-auto max-w-md space-y-4 px-4 py-16">
        <ErrorAlert
          message={errorMessage(error, 'Could not load this workspace.')}
        />
        <p className="text-sm text-text-muted">
          <TextLink to="/workspaces">Back to your workspaces</TextLink>
        </p>
      </main>
    );
  }

  if (notFound || workspace === null) {
    return (
      <main className="mx-auto max-w-md space-y-2 px-4 py-16">
        <h1 className="text-xl font-semibold">Workspace not found</h1>
        <p className="text-sm text-text-muted">
          That workspace does not exist, or you are not a member of it.{' '}
          <TextLink to="/workspaces">Back to your workspaces</TextLink>.
        </p>
      </main>
    );
  }

  return (
    <>
      <main className="flex min-w-0 flex-1 flex-col">
        <PageHeader
          className="screen-only"
          title={title ?? workspace.name}
          titleAccessory={titleAccessory}
          actions={actions}
          toolbar={toolbar}
          leading={
            <>
              <FrameButtons />
              {leading}
            </>
          }
        />
        <Body flush={flush}>{children}</Body>
      </main>

      <PeekPane />
    </>
  );
};

/** Renders a page in the frame above it, or in a frame of its own without one. */
export const WorkspaceShell: React.FC<WorkspaceShellProps> = (props) =>
  useWorkspaceFrame() === null ? (
    <WorkspaceFrame>
      <ShellPage {...props} />
    </WorkspaceFrame>
  ) : (
    <ShellPage {...props} />
  );

export default WorkspaceShell;
