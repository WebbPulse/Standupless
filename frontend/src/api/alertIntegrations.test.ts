/**
 * The alert integration routes: each call's verb, path and body, which a wrong
 * value would type-check and fail only against a live backend.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createAlertIntegration,
  deleteAlertIntegration,
  listAlertIntegrations,
  rotateAlertIntegrationKey,
  updateAlertIntegration,
} from './alertIntegrations';
import type { AlertIntegrationBody } from '../types/Api';
import { withoutParse } from '../test/clientOptions';

const request =
  vi.fn<(verb: string, path: string, body?: unknown) => Promise<unknown>>();

vi.mock('./client', () => ({
  default: {
    get: (path: string, options?: unknown) =>
      request('get', path, withoutParse(options)),
    post: (path: string, body?: unknown) => request('post', path, body),
    patch: (path: string, body?: unknown) => request('patch', path, body),
    delete: (path: string) => request('delete', path),
  },
}));

const ROOT = '/workspaces/ws-1/teams/team-1/alert-integrations';

const body: AlertIntegrationBody = {
  name: 'Uptime',
  default_policy_id: 'pol-1',
  routes: [],
};

beforeEach(() => {
  request.mockReset();
  request.mockResolvedValue({ data: {} });
});

describe('alert integrations', () => {
  it('lists with the abort signal', async () => {
    const { signal } = new AbortController();
    await listAlertIntegrations('ws-1', 'team-1', signal);
    expect(request).toHaveBeenCalledWith('get', ROOT, { signal });
  });

  it('creates, patches, rotates and deletes', async () => {
    await createAlertIntegration('ws-1', 'team-1', body);
    await updateAlertIntegration('ws-1', 'team-1', 'int-1', body);
    await rotateAlertIntegrationKey('ws-1', 'team-1', 'int-1');
    await deleteAlertIntegration('ws-1', 'team-1', 'int-1');
    expect(request.mock.calls).toEqual([
      ['post', ROOT, body],
      ['patch', `${ROOT}/int-1`, body],
      ['post', `${ROOT}/int-1/rotate-key`, undefined],
      ['delete', `${ROOT}/int-1`],
    ]);
  });
});
