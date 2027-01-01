/**
 * The workspace chrome around every page under `/w/:slug`: the sidebar on the
 * darker app background and one inset panel beside it that holds the page. On
 * a phone the sidebar becomes a drawer opened from the page bar and the panel
 * runs edge to edge. On a desktop the viewer can drag the sidebar's edge to
 * resize it and collapse it with `[`, after which the left edge shows it as an
 * overlay on hover.
 *
 * On a settings page the grouped settings sidebar takes the app sidebar's
 * place in every one of those spots. On a phone it opens as a full screen list
 * instead of a drawer, from a back button in the page bar, so a settings page
 * reads as one step into that list.
 *
 * {@link WorkspaceLayout} mounts one frame above the routes, so a page that
 * moves from its loading state to its content, and a change of page, replace
 * only what is inside the panel. Drawing the sidebar again costs seconds on a
 * slow device in a workspace with many teams.
 *
 * Until the workspace is known the frame draws no chrome and its two elements
 * take no part in the layout, so the page's own resolving, error and not-found
 * states fill the screen. The elements stay in place, so the page inside is
 * not mounted afresh when the workspace arrives.
 *
 * The frame outlives the pages, so a change of address closes the drawer for
 * good, and the hover overlay is forgotten once the sidebar is pinned open.
 *
 * The frame is positioned and clips, and so is the sidebar's column, so an
 * absolutely positioned element anywhere inside, such as a visually hidden
 * live region below the fold of the sidebar, can never stretch the app shell
 * into a second scroller. The sidebar is screen only, so a printed page is the
 * page alone.
 */

import type React from 'react';
import { useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { LuX } from 'react-icons/lu';
import { useLocation } from 'react-router-dom';
import { cn } from '@webbpulse/ui';
import { useDesktopNotifications } from '../../hooks/useDesktopNotifications';
import { useInSettings } from '../../hooks/useSettingsLayout';
import { useSidebarLayout } from '../../hooks/useSidebarLayout';
import { useWorkspace } from '../../hooks/useWorkspace';
import {
  WorkspaceFrameContext,
  type WorkspaceFrameState,
} from '../../hooks/useWorkspaceFrame';
import { isSettingsPath } from '../../lib/settingsReturn';
import { IconButton } from '../ui/button';
import SettingsSidebar from './SettingsSidebar';
import Sidebar from './Sidebar';
import SidebarResizeHandle from './SidebarResizeHandle';

/** Props for WorkspaceFrame: the pages it holds. */
export interface WorkspaceFrameProps {
  children: ReactNode;
}

/** Renders the workspace chrome with the page in its panel. */
export const WorkspaceFrame: React.FC<WorkspaceFrameProps> = ({ children }) => {
  const resolved = useWorkspace();
  const workspace =
    resolved.isLoading || resolved.notFound ? null : resolved.workspace;
  useDesktopNotifications(resolved.workspace);
  const location = useLocation();
  const underSettingsLayout = useInSettings();
  const inSettings = underSettingsLayout || isSettingsPath(location.pathname);
  const [openedAt, setOpenedAt] = useState<string | null>(null);
  const drawerOpen = openedAt === location.pathname;
  if (openedAt !== null && !drawerOpen) setOpenedAt(null);
  const closeDrawer = () => {
    setOpenedAt(null);
  };
  const drawer = useRef<HTMLDivElement>(null);
  const layout = useSidebarLayout();
  const { collapsed, setCollapsed } = layout;
  const [peeking, setPeeking] = useState(false);
  const showPeek = collapsed && peeking;
  if (peeking && (!collapsed || workspace === null)) setPeeking(false);

  useEffect(() => {
    if (!drawerOpen) return;
    const previous = document.activeElement as HTMLElement | null;
    drawer.current?.querySelector<HTMLElement>('nav a[href]')?.focus();
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      event.stopPropagation();
      setOpenedAt(null);
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      previous?.focus();
    };
  }, [drawerOpen]);

  const frame = useMemo<WorkspaceFrameState>(
    () => ({
      inSettings,
      collapsed,
      openDrawer: () => {
        setOpenedAt(location.pathname);
      },
      expand: () => {
        setCollapsed(false);
      },
    }),
    [inSettings, collapsed, setCollapsed, location.pathname]
  );

  return (
    <div
      className={
        workspace === null
          ? 'contents'
          : 'relative flex min-h-0 flex-1 overflow-clip bg-app'
      }
      data-testid={workspace === null ? undefined : 'signed-in'}
    >
      {workspace !== null &&
        (collapsed ? (
          <div
            data-testid="sidebar-hover-zone"
            aria-hidden="true"
            className="screen-only absolute inset-y-0 left-0 z-40 hidden w-2 lg:block"
            onMouseEnter={() => setPeeking(true)}
          />
        ) : (
          <aside
            data-testid="sidebar-frame"
            className="screen-only relative hidden min-h-0 shrink-0 overflow-hidden lg:block"
            style={{ width: layout.width }}
          >
            {inSettings ? (
              <SettingsSidebar
                workspace={workspace}
                onCollapse={() => setCollapsed(true)}
              />
            ) : (
              <Sidebar
                key={workspace.id}
                workspace={workspace}
                onCollapse={() => setCollapsed(true)}
              />
            )}
            <SidebarResizeHandle
              width={layout.width}
              onResize={layout.setWidth}
              onReset={layout.resetWidth}
            />
          </aside>
        ))}

      {workspace !== null && showPeek && (
        <aside
          data-testid="sidebar-peek"
          aria-label="Sidebar"
          className="screen-only absolute inset-y-2 left-0 z-40 hidden min-h-0 animate-[drawer-in_140ms_ease-out] overflow-hidden rounded-r-lg border border-l-0 border-line shadow-overlay lg:block"
          style={{ width: layout.width }}
          onMouseLeave={() => setPeeking(false)}
        >
          {inSettings ? (
            <SettingsSidebar workspace={workspace} />
          ) : (
            <Sidebar key={workspace.id} workspace={workspace} />
          )}
        </aside>
      )}

      {workspace !== null && drawerOpen && inSettings && (
        <div
          ref={drawer}
          role="dialog"
          aria-modal="true"
          aria-label="Settings"
          className="fixed inset-0 z-50 flex animate-[backdrop-in_160ms_ease-out] pt-[env(safe-area-inset-top)] pb-[env(safe-area-inset-bottom)] lg:hidden"
        >
          <SettingsSidebar
            workspace={workspace}
            fullScreen
            onNavigate={() => closeDrawer()}
          />
          <div className="absolute top-2 right-2">
            <IconButton
              label="Close settings list"
              onClick={() => closeDrawer()}
            >
              <LuX className="h-4 w-4" />
            </IconButton>
          </div>
        </div>
      )}

      {workspace !== null && drawerOpen && !inSettings && (
        <div
          ref={drawer}
          role="dialog"
          aria-modal="true"
          aria-label="Navigation"
          className="fixed inset-0 z-50 flex lg:hidden"
        >
          <div
            className="absolute inset-0 animate-[backdrop-in_160ms_ease-out] bg-black/40 dark:bg-black/60"
            onClick={() => closeDrawer()}
            aria-hidden="true"
          />
          <div
            data-testid="navigation-drawer-panel"
            className="relative flex h-full w-[min(18rem,calc(100vw-4rem))] animate-[drawer-in_180ms_ease-out] flex-col border-r border-line bg-app pt-[var(--safe-area-inset-top,env(safe-area-inset-top,0px))] pb-[var(--safe-area-inset-bottom,env(safe-area-inset-bottom,0px))] shadow-overlay"
          >
            <Sidebar
              key={workspace.id}
              workspace={workspace}
              onNavigate={() => closeDrawer()}
            />
            <div className="absolute top-[calc(var(--safe-area-inset-top,env(safe-area-inset-top,0px))+0.5rem)] left-full ml-2">
              <IconButton
                label="Close navigation"
                variant="secondary"
                onClick={() => closeDrawer()}
              >
                <LuX className="h-4 w-4" />
              </IconButton>
            </div>
          </div>
        </div>
      )}

      <div
        data-testid={workspace === null ? undefined : 'content-panel'}
        data-safe-area-bottom={workspace === null ? undefined : ''}
        className={
          workspace === null
            ? 'contents'
            : cn(
                'flex min-w-0 flex-1 overflow-hidden bg-bg lg:my-2 lg:mr-2 lg:rounded-lg lg:border lg:border-line lg:shadow-xs',
                collapsed && 'lg:ml-2'
              )
        }
      >
        <WorkspaceFrameContext.Provider value={frame}>
          {children}
        </WorkspaceFrameContext.Provider>
      </div>
    </div>
  );
};

export default WorkspaceFrame;
