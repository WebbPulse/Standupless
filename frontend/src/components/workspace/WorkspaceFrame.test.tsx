/**
 * The workspace frame outlives the pages inside it: a page moving from its
 * loading shell to its ready shell, and a change of page, keep the same
 * sidebar mounted. A frame above the settings layout tells a settings page by
 * its address, the page bar's buttons reach the frame's drawer and sidebar,
 * and while the workspace is being resolved only the page's own state shows.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { useEffect, useState } from 'react';
import type React from 'react';
import {
  Link,
  MemoryRouter,
  Route,
  Routes,
  useNavigate,
} from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  resetSidebarLayout,
  setSidebarCollapsed,
} from '../../hooks/useSidebarLayout';
import type { WorkspaceContextType } from '../../contexts/WorkspaceContextDefinition';
import WorkspaceFrame from './WorkspaceFrame';
import WorkspaceShell from './WorkspaceShell';

/** What the mocked workspace lookup answers, and how often things mounted. */
const held = vi.hoisted(() => ({
  resolved: {},
  sidebarMounts: 0,
  pageMounts: 0,
}));

vi.mock('../../hooks/useWorkspace', () => ({
  useWorkspace: () => held.resolved,
}));

vi.mock('../../hooks/useDesktopNotifications', () => ({
  useDesktopNotifications: () => undefined,
}));

vi.mock('./Sidebar', async () => {
  const react = await import('react');
  return {
    default: () => {
      react.useEffect(() => {
        held.sidebarMounts += 1;
      }, []);
      return <nav data-testid="sidebar" />;
    },
  };
});

vi.mock('./SettingsSidebar', () => ({
  default: () => <nav data-testid="settings-sidebar" />,
}));

vi.mock('./PeekPane', () => ({
  PeekPane: () => null,
}));

const READY: Partial<WorkspaceContextType> = {
  workspace: {
    id: 'w1',
    name: 'Acme',
    slug: 'acme',
    role: 'owner',
  } as WorkspaceContextType['workspace'],
  isLoading: false,
  notFound: false,
  error: null,
};

const RESOLVING: Partial<WorkspaceContextType> = {
  workspace: null,
  isLoading: true,
  notFound: false,
  error: null,
};

/** The ready half of the page, in a shell at a different place in the tree. */
const ReadyView: React.FC = () => {
  const navigate = useNavigate();
  return (
    <WorkspaceShell title="Issues">
      <button type="button" onClick={() => void navigate('/w/acme/inbox')}>
        Go to inbox
      </button>
    </WorkspaceShell>
  );
};

/** A page that draws a loading shell first, as the team issues page does. */
const IssuesPage: React.FC = () => {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    held.pageMounts += 1;
  }, []);
  if (ready) return <ReadyView />;
  return (
    <WorkspaceShell title="Issues">
      <button type="button" onClick={() => setReady(true)}>
        Finish loading
      </button>
    </WorkspaceShell>
  );
};

/** The frame above the routes, as the workspace layout mounts it. */
const Framed: React.FC = () => (
  <WorkspaceFrame>
    <Routes>
      <Route path="/w/acme" element={<IssuesPage />} />
      <Route
        path="/w/acme/inbox"
        element={
          <WorkspaceShell title="Inbox">
            <p>inbox body</p>
            <Link to="/w/acme/settings/labels">Go to labels</Link>
          </WorkspaceShell>
        }
      />
      <Route
        path="/w/acme/settings/labels"
        element={
          <WorkspaceShell title="Labels">
            <p>labels body</p>
            <Link to="/w/acme/inbox">Back to inbox</Link>
          </WorkspaceShell>
        }
      />
    </Routes>
  </WorkspaceFrame>
);

/** Mounts the frame at an address. */
const renderAt = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Framed />
    </MemoryRouter>
  );

beforeEach(() => {
  resetSidebarLayout();
  held.resolved = READY;
  held.sidebarMounts = 0;
  held.pageMounts = 0;
});

describe('WorkspaceFrame', () => {
  it('keeps the sidebar mounted from the loading shell to the ready page and on to the next page', () => {
    renderAt('/w/acme');
    const sidebar = screen.getByTestId('sidebar');

    fireEvent.click(screen.getByRole('button', { name: 'Finish loading' }));
    expect(screen.getByTestId('sidebar')).toBe(sidebar);

    fireEvent.click(screen.getByRole('button', { name: 'Go to inbox' }));
    expect(screen.getByText('inbox body')).toBeInTheDocument();
    expect(screen.getByTestId('sidebar')).toBe(sidebar);
    expect(held.sidebarMounts).toBe(1);
    expect(screen.getAllByTestId('signed-in')).toHaveLength(1);
  });

  it('draws only the page state while resolving, then keeps the page mounted', () => {
    held.resolved = RESOLVING;
    const { rerender } = renderAt('/w/acme');
    expect(
      screen.getByRole('status', { name: 'Loading workspace' })
    ).toBeInTheDocument();
    expect(screen.queryByTestId('signed-in')).toBeNull();
    expect(screen.queryByTestId('sidebar')).toBeNull();

    held.resolved = READY;
    rerender(
      <MemoryRouter initialEntries={['/w/acme']}>
        <Framed />
      </MemoryRouter>
    );
    expect(screen.getByTestId('signed-in')).toBeInTheDocument();
    expect(screen.getByTestId('sidebar')).toBeInTheDocument();
    expect(held.pageMounts).toBe(1);
  });

  it('draws no sidebar for a workspace the viewer cannot open', () => {
    held.resolved = { ...RESOLVING, isLoading: false, notFound: true };
    renderAt('/w/acme');
    expect(
      screen.getByRole('heading', { name: 'Workspace not found' })
    ).toBeInTheDocument();
    expect(screen.queryByTestId('sidebar')).toBeNull();
  });

  it('shows the settings sidebar for a settings address', () => {
    renderAt('/w/acme/settings/labels');
    expect(screen.getByTestId('settings-sidebar')).toBeInTheDocument();
    expect(screen.queryByTestId('sidebar')).toBeNull();
    expect(
      screen.getByRole('button', { name: 'All settings' })
    ).toBeInTheDocument();
  });

  it('opens the navigation drawer from the page bar', () => {
    renderAt('/w/acme/inbox');
    fireEvent.click(screen.getByRole('button', { name: 'Open navigation' }));
    expect(
      screen.getByRole('dialog', { name: 'Navigation' })
    ).toBeInTheDocument();
  });

  it('brings a collapsed sidebar back from the page bar', () => {
    act(() => setSidebarCollapsed(true));
    renderAt('/w/acme/inbox');
    expect(screen.queryByTestId('sidebar')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Expand sidebar' }));
    expect(screen.getByTestId('sidebar')).toBeInTheDocument();
  });

  it('keeps the drawer closed on returning to the page it was left open on', () => {
    renderAt('/w/acme/inbox');
    fireEvent.click(screen.getByRole('button', { name: 'Open navigation' }));
    expect(
      screen.getByRole('dialog', { name: 'Navigation' })
    ).toBeInTheDocument();

    fireEvent.click(screen.getByText('Go to labels'));
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(screen.getByText('Back to inbox'));

    expect(screen.getByText('inbox body')).toBeInTheDocument();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('forgets the hover overlay once the sidebar is pinned', () => {
    act(() => setSidebarCollapsed(true));
    renderAt('/w/acme/inbox');
    fireEvent.mouseEnter(screen.getByTestId('sidebar-hover-zone'));
    expect(screen.getByTestId('sidebar-peek')).toBeInTheDocument();

    act(() => setSidebarCollapsed(false));
    expect(screen.getByTestId('sidebar-frame')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Go to labels'));
    act(() => setSidebarCollapsed(true));

    expect(screen.getByTestId('sidebar-hover-zone')).toBeInTheDocument();
    expect(screen.queryByTestId('sidebar-peek')).toBeNull();
  });
});
