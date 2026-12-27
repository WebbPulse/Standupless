/**
 * The sync routes: the reference and issue page reads are workspace scoped,
 * the page read carries its team, phase and cursor, the change pull posts its
 * cursor map, and an answer that does not match the contract is refused.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getSyncIssuePage,
  getSyncReference,
  pullSyncChanges,
  syncPath,
} from './sync';
import { withoutParse } from '../test/clientOptions';
import { syncReference } from '../test/localStore';

const get = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();
const post =
  vi.fn<(path: string, body: unknown, options?: unknown) => Promise<unknown>>();

vi.mock('./client', () => ({
  default: {
    get: (path: string, options?: unknown) => get(path, withoutParse(options)),
    post: (path: string, body: unknown, options?: unknown) =>
      post(path, body, withoutParse(options)),
  },
}));

beforeEach(() => {
  get.mockReset();
  post.mockReset();
});

describe('sync routes', () => {
  it('reads the reference under the workspace', async () => {
    const body = syncReference(['eng']);
    get.mockResolvedValue({ data: body });

    await expect(getSyncReference('ws-1')).resolves.toEqual(body);
    expect(get).toHaveBeenCalledWith(
      '/workspaces/ws-1/sync/reference',
      undefined
    );
  });

  it('reads a page by team, phase and cursor', async () => {
    get.mockResolvedValue({
      data: { issues: [], next_cursor: null, team_cursor: 'c' },
    });

    const page = await getSyncIssuePage('ws-1', 'eng', 'closed', 'p2');

    expect(page.team_cursor).toBe('c');
    expect(get).toHaveBeenCalledWith(`${syncPath('ws-1')}/issues`, {
      query: { team_id: 'eng', phase: 'closed', cursor: 'p2' },
    });
  });

  it('leaves the cursor out of the first page', async () => {
    get.mockResolvedValue({ data: { issues: [] } });

    await getSyncIssuePage('ws-1', 'eng', 'active', null);

    expect(get).toHaveBeenCalledWith('/workspaces/ws-1/sync/issues', {
      query: { team_id: 'eng', phase: 'active' },
    });
  });

  it('refuses a page that does not match the contract', async () => {
    get.mockResolvedValue({ data: { issues: [{ id: 'x' }] } });

    await expect(
      getSyncIssuePage('ws-1', 'eng', 'active', null)
    ).rejects.toThrow();
  });

  it('posts the cursor map and reference tag to the change feed', async () => {
    post.mockResolvedValue({
      data: {
        teams: [{ team_id: 'eng', cursor: 'c2', removed_ids: ['x'] }],
        teams_removed: ['ops'],
      },
    });

    const changes = await pullSyncChanges('ws-1', {
      cursors: { eng: 'c1' },
      reference_etag: 'etag-1',
    });

    expect(changes.teams[0]).toMatchObject({
      team_id: 'eng',
      cursor: 'c2',
      removed_ids: ['x'],
      issues: [],
      resync_required: false,
    });
    expect(changes.teams_removed).toEqual(['ops']);
    expect(changes.reference).toBeNull();
    expect(post).toHaveBeenCalledWith(
      '/workspaces/ws-1/sync/changes',
      { cursors: { eng: 'c1' }, reference_etag: 'etag-1' },
      undefined
    );
  });

  it('refuses a change pull that does not match the contract', async () => {
    post.mockResolvedValue({ data: { teams: [{ team_id: 'eng' }] } });

    await expect(pullSyncChanges('ws-1', { cursors: {} })).rejects.toThrow();
  });
});
