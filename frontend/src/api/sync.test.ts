/**
 * The sync routes: the reference and issue page reads are workspace scoped,
 * the page read carries its team, phase and cursor, and an answer that does
 * not match the contract is refused.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import { getSyncIssuePage, getSyncReference, syncPath } from './sync';
import { withoutParse } from '../test/clientOptions';
import { syncReference } from '../test/localStore';

const get = vi.fn<(path: string, options?: unknown) => Promise<unknown>>();

vi.mock('./client', () => ({
  default: {
    get: (path: string, options?: unknown) => get(path, withoutParse(options)),
  },
}));

beforeEach(() => {
  get.mockReset();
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
});
