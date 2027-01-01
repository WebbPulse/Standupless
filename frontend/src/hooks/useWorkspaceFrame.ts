/**
 * What the workspace frame offers the page inside it: how to open the
 * navigation drawer and bring back a collapsed sidebar, which the page bar
 * draws buttons for. The frame sits above every page in the workspace layout,
 * so a page reads it from context, and null means no frame is mounted above.
 */

import { createContext, useContext } from 'react';

/** The frame's navigation controls, as the page bar uses them. */
export interface WorkspaceFrameState {
  /** Whether the frame shows the settings list in place of the app sidebar. */
  inSettings: boolean;
  /** Whether the desktop sidebar is collapsed. */
  collapsed: boolean;
  /** Opens the phone's navigation drawer, or its settings list. */
  openDrawer: () => void;
  /** Brings the collapsed desktop sidebar back. */
  expand: () => void;
}

/** The frame above the page, or null outside one. */
export const WorkspaceFrameContext = createContext<WorkspaceFrameState | null>(
  null
);

/**
 * The frame above the page.
 *
 * @returns Its navigation controls, or null when no frame is mounted above.
 */
export const useWorkspaceFrame = (): WorkspaceFrameState | null =>
  useContext(WorkspaceFrameContext);
