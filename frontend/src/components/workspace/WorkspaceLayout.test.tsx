/**
 * The workspace layout owns the frame around every page, so following a link
 * from one page to another swaps the page and keeps the sidebar that was
 * already drawn.
 */

import { fireEvent, render, screen } from '@testing-library/react';
import type React from 'react';
import type { ReactNode } from 'react';
import { Link, MemoryRouter, Route, Routes } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import WorkspaceLayout from './WorkspaceLayout';
import WorkspaceShell from './WorkspaceShell';

const passThrough = vi.hoisted(() => ({
  default: ({ children }: { children?: ReactNode }) => children,
}));
const nothing = vi.hoisted(() => ({ default: () => null }));

vi.mock('../../hooks/useWorkspace', () => {
  const resolved = {
    workspace: { id: 'w1', name: 'Acme', slug: 'acme', role: 'owner' },
    workspaces: [],
    isLoading: false,
    notFound: false,
    error: null,
  };
  return { useWorkspace: () => resolved };
});
vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({ user: { id: 'u1' }, logout: () => Promise.resolve() }),
}));
vi.mock('../../hooks/useTeam', () => {
  const teams: never[] = [];
  return { useTeam: () => ({ teams }) };
});
vi.mock('../../hooks/useTeamRouteReads', () => ({
  useTeamRouteReads: () => undefined,
}));
vi.mock('../../hooks/useDesktopNotifications', () => ({
  useDesktopNotifications: () => undefined,
}));
vi.mock('../../hooks/useCustomEmojiList', () => ({
  usePublishCustomEmoji: () => undefined,
}));
vi.mock('../../lib/queryPersistence', () => ({
  useQueryPersistence: () => undefined,
}));
vi.mock('../../lib/localStore/useLocalStore', () => ({
  useLocalStore: () => undefined,
}));
vi.mock('../../lib/secondaryReads', () => ({
  useSecondaryReadsOpen: () => false,
}));
vi.mock('../../contexts/TeamsContext', () => passThrough);
vi.mock('../../contexts/SidebarDataContext', () => passThrough);
vi.mock('../../contexts/MentionDirectoryContext', () => passThrough);
vi.mock('./LeaveWorkspaceProvider', () => passThrough);
vi.mock('../command/CommandPalette', () => nothing);
vi.mock('../shortcuts/GlobalShortcuts', () => nothing);
vi.mock('../desktop/DesktopInboxReporter', () => nothing);
vi.mock('../mobile/MobilePushRegistrar', () => nothing);
vi.mock('../planning/CreatePlanningHost', () => nothing);
vi.mock('./CustomizeSidebarDialog', () => nothing);
vi.mock('./Sidebar', () => ({
  default: () => <nav data-testid="sidebar" />,
}));

/** A first page, with a link to the second. */
const HomePage: React.FC = () => (
  <WorkspaceShell title="Home">
    <Link to="/w/acme/inbox">Open inbox</Link>
  </WorkspaceShell>
);

/** A second page, a component of its own as every routed page is. */
const InboxPage: React.FC = () => (
  <WorkspaceShell title="Inbox">
    <p>inbox body</p>
  </WorkspaceShell>
);

it('keeps the sidebar mounted from one page to the next', async () => {
  render(
    <MemoryRouter initialEntries={['/w/acme']}>
      <Routes>
        <Route path="/w/:slug" element={<WorkspaceLayout />}>
          <Route index element={<HomePage />} />
          <Route path="inbox" element={<InboxPage />} />
        </Route>
      </Routes>
    </MemoryRouter>
  );
  const sidebar = screen.getByTestId('sidebar');

  fireEvent.click(screen.getByRole('link', { name: 'Open inbox' }));

  expect(await screen.findByText('inbox body')).toBeInTheDocument();
  expect(screen.getByTestId('sidebar')).toBe(sidebar);
});
