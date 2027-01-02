/**
 * The escalation policy routes: each call's verb, path and body, which a wrong
 * value would type-check and fail only against a live backend.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createEscalationPolicy,
  deleteEscalationPolicy,
  listEscalationPolicies,
  updateEscalationPolicy,
} from './escalation';
import type { EscalationPolicyBody } from '../types/Api';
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

const ROOT = '/workspaces/ws-1/teams/team-1/escalation-policies';

const body: EscalationPolicyBody = {
  name: 'Production',
  description: '',
  steps: [{ targets: [{ kind: 'user', id: 'u-1' }], delay_minutes: 30 }],
  repeat: 0,
};

beforeEach(() => {
  request.mockReset();
  request.mockResolvedValue({ data: {} });
});

describe('escalation policies', () => {
  it('lists with the abort signal', async () => {
    const { signal } = new AbortController();
    await listEscalationPolicies('ws-1', 'team-1', signal);
    expect(request).toHaveBeenCalledWith('get', ROOT, { signal });
  });

  it('creates, patches and deletes', async () => {
    await createEscalationPolicy('ws-1', 'team-1', body);
    await updateEscalationPolicy('ws-1', 'team-1', 'pol-1', body);
    await deleteEscalationPolicy('ws-1', 'team-1', 'pol-1');
    expect(request.mock.calls).toEqual([
      ['post', ROOT, body],
      ['patch', `${ROOT}/pol-1`, body],
      ['delete', `${ROOT}/pol-1`],
    ]);
  });
});
