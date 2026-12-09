/**
 * The invites section. The behaviour worth pinning is the new invite's link:
 * it carries the token, comes back from the create alone, and is shown once
 * outside the live region that announces the invite.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { liveRegionContent } from '../../test/liveRegions';
import type {
  InviteCreate,
  InviteCreatedRead,
  WorkspaceRead,
} from '../../types/Api';
import InvitesSection from './InvitesSection';

const createInvite =
  vi.fn<(body: InviteCreate) => Promise<InviteCreatedRead>>();

vi.mock('../../api/workspaces', () => ({
  createInvite: (_workspaceId: string, body: InviteCreate) =>
    createInvite(body),
  listInvites: () => Promise.resolve([]),
  revokeInvite: () => Promise.resolve(),
}));

vi.mock('./InviteLinkSection', () => ({ default: () => null }));

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/** A member's workspace, so the pending list is not drawn. */
const workspace: WorkspaceRead = {
  id: 'ws-1',
  name: 'Engineering',
  slug: 'engineering',
  plan: 'free',
  created_at: '2026-09-18T00:00:00Z',
  role: 'member',
};

beforeEach(() => {
  createInvite.mockReset();
});

describe('InvitesSection', () => {
  it('shows a new invite link once, outside the live region', async () => {
    createInvite.mockResolvedValue({
      invite_id: 'inv-1',
      email: 'ada@example.test',
      role: 'member',
      invited_by: 'user-1',
      expires_at: '2026-12-16T00:00:00Z',
      created_at: '2026-12-09T00:00:00Z',
      token: 'inv_tok_secret',
    });
    const user = userEvent.setup();
    render(<InvitesSection workspace={workspace} />);

    await user.type(screen.getByLabelText('Email'), 'ada@example.test');
    await user.click(screen.getByRole('button', { name: 'Create invite' }));

    await waitFor(() => {
      expect(createInvite).toHaveBeenCalledWith({
        email: 'ada@example.test',
        role: 'member',
      });
    });
    expect(await screen.findByText(/inv_tok_secret/)).toBeInTheDocument();
    expect(liveRegionContent()).toContain(
      'Invite created for ada@example.test'
    );
    expect(liveRegionContent()).not.toContain('inv_tok_secret');

    await user.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByText(/inv_tok_secret/)).not.toBeInTheDocument();
  });
});
