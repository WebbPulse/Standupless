/**
 * The API keys section. The behaviour worth pinning is the minted secret: it
 * is shown once, outside the live region that announces the mint, copies and
 * announces the copy, and a workspace key shows in the list straight away.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { liveRegionContent } from '../../test/liveRegions';
import type {
  ApiKeyCreate,
  ApiKeyCreatedRead,
  ApiKeyListScope,
  ApiKeyRead,
  WorkspaceRead,
} from '../../types/Api';
import ApiKeysSection from './ApiKeysSection';

const listApiKeys = vi.fn<(scope: ApiKeyListScope) => Promise<ApiKeyRead[]>>();
const createApiKey =
  vi.fn<(body: ApiKeyCreate) => Promise<ApiKeyCreatedRead>>();

vi.mock('../../api/access', () => ({
  listApiKeys: (
    _workspaceId: string,
    query: { scope?: ApiKeyListScope } = {}
  ) => listApiKeys(query.scope ?? 'mine'),
  createApiKey: (_workspaceId: string, body: ApiKeyCreate) =>
    createApiKey(body),
  revokeApiKey: () => Promise.resolve(),
}));

vi.mock('../../api/workspaces', () => ({
  listMembers: () => Promise.resolve([]),
}));

vi.mock('../../hooks/useTeams', () => ({
  useTeamsFor: () => ({
    data: [],
    isLoading: false,
    error: null,
    refetch: () => Promise.resolve(),
    workspaceId: 'ws-1',
  }),
}));

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

const writeText = vi.fn((_text: string) => Promise.resolve());

/** A user session whose clipboard is the spy, installed after userEvent's own. */
const setup = () => {
  const user = userEvent.setup();
  Object.defineProperty(globalThis.navigator, 'clipboard', {
    value: { writeText },
    configurable: true,
  });
  return user;
};

/** An admin's workspace, so the workspace listing and kind are offered. */
const workspace: WorkspaceRead = {
  id: 'ws-1',
  name: 'Engineering',
  slug: 'engineering',
  plan: 'free',
  created_at: '2026-09-18T00:00:00Z',
  role: 'admin',
};

/** A listed key in the shape the contract answers with. */
const key = (over: Partial<ApiKeyRead> = {}): ApiKeyRead => ({
  key_id: 'key-1',
  name: 'CI',
  kind: 'user',
  prefix: 'wpk_abc12345',
  scopes: ['issues:read'],
  created_by: 'user-1',
  created_at: '2026-12-09T00:00:00Z',
  expires_at: null,
  last_used_at: null,
  revoked_at: null,
  ...over,
});

beforeEach(() => {
  listApiKeys.mockReset();
  createApiKey.mockReset();
  writeText.mockClear();
});

describe('ApiKeysSection', () => {
  it('shows a minted secret outside the live region and announces the copy', async () => {
    listApiKeys.mockResolvedValue([]);
    createApiKey.mockResolvedValue({
      ...key(),
      secret: 'wpk_plaintext_secret',
    });
    const user = setup();
    render(<ApiKeysSection workspace={workspace} />);

    await user.type(await screen.findByLabelText('Name'), 'CI');
    await user.click(screen.getByRole('button', { name: 'Mint key' }));

    expect(await screen.findByText('wpk_plaintext_secret')).toBeInTheDocument();
    expect(liveRegionContent()).toContain('This is the only time the key');
    expect(liveRegionContent()).not.toContain('wpk_plaintext_secret');

    await user.click(screen.getByRole('button', { name: 'Copy key' }));
    expect(writeText).toHaveBeenCalledWith('wpk_plaintext_secret');
    await waitFor(() => {
      expect(liveRegionContent()).toContain('Copied');
    });
    expect(liveRegionContent()).not.toContain('wpk_plaintext_secret');
  });

  it('lists a newly minted workspace key without changing the filter', async () => {
    const minted = key({ key_id: 'key-ws', name: 'Bot', kind: 'workspace' });
    listApiKeys.mockImplementation((scope) =>
      Promise.resolve(scope === 'workspace' ? [minted] : [])
    );
    createApiKey.mockResolvedValue({ ...minted, secret: 'wpk_ws_secret' });
    const user = setup();
    render(<ApiKeysSection workspace={workspace} />);

    expect(
      await screen.findByText('There are no API keys yet.')
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText('Name'), 'Bot');
    await user.selectOptions(screen.getByLabelText('Kind'), 'workspace');
    await user.click(screen.getByRole('button', { name: 'Mint key' }));

    expect(await screen.findByText('wpk_ws_secret')).toBeInTheDocument();
    expect(screen.getByLabelText('Show')).toHaveValue('workspace');
    const list = await screen.findByRole('list');
    expect(within(list).getByText('Bot')).toBeInTheDocument();
    expect(listApiKeys).toHaveBeenCalledWith('workspace');
  });
});
