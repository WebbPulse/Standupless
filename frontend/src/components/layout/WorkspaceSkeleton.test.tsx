/**
 * The placeholder chrome holds the sidebar at the viewer's own size, so the
 * real sidebar lands where the placeholder stood.
 */

import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import {
  resetSidebarLayout,
  setSidebarCollapsed,
  setSidebarWidth,
} from '../../hooks/useSidebarLayout';
import WorkspaceSkeleton from './WorkspaceSkeleton';

beforeEach(() => {
  resetSidebarLayout();
});

describe('WorkspaceSkeleton', () => {
  it('announces the wait with the label given', () => {
    render(<WorkspaceSkeleton label="Loading workspace" />);
    expect(
      screen.getByRole('status', { name: 'Loading workspace' })
    ).toBeInTheDocument();
  });

  it('holds the sidebar at the width the viewer dragged it to', () => {
    setSidebarWidth(300);
    render(<WorkspaceSkeleton />);
    expect(screen.getByTestId('workspace-skeleton-sidebar')).toHaveStyle({
      width: '300px',
    });
  });

  it('draws no sidebar when the viewer collapsed it', () => {
    setSidebarCollapsed(true);
    render(<WorkspaceSkeleton />);
    expect(screen.queryByTestId('workspace-skeleton-sidebar')).toBeNull();
  });
});
