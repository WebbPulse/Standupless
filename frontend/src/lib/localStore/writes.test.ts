/**
 * Issue edits through the local store: an edit shows before the write
 * answers, a refusal rolls back to the server's row with a notice naming the
 * issue, a delta that lands while an edit is pending keeps the edit shown
 * until the answer, dropped requests are retried before rolling back, edits
 * are refused offline and past the cap, and one issue's edits go out in order.
 */

import { ApiError, ApiNetworkError } from '@webbpulse/api-client';
import { beforeEach, describe, expect, it } from 'vitest';
import { syncIssue } from '../../test/localStore';
import type { IssueRead } from '../../types/Api';
import { LocalMirror } from './mirror';
import type { SyncIssue } from './types';
import {
  IssueWriter,
  type IssueFieldPatch,
  type IssueWriterOptions,
} from './writes';

/** One write the fake server has been sent and not yet answered. */
interface Sent {
  issueId: string;
  patch: IssueFieldPatch;
  answer: (issue: IssueRead) => void;
  fail: (cause: unknown) => void;
}

let mirror: LocalMirror;
let sent: Sent[];
let notices: string[];
let landed: string[];
let online: boolean;
let waits: number[];

/**
 * Builds a writer over the mirror whose writes wait to be answered by hand.
 *
 * @param overrides - Options to change.
 * @returns The writer.
 */
const writer = (overrides: Partial<IssueWriterOptions> = {}): IssueWriter => {
  let next = 0;
  return new IssueWriter({
    mirror,
    send: (issueId, patch) =>
      new Promise<IssueRead>((resolve, reject) => {
        sent.push({ issueId, patch, answer: resolve, fail: reject });
      }),
    isOnline: () => online,
    notify: (message) => {
      notices.push(message);
    },
    onLanded: (issueId) => {
      landed.push(issueId);
    },
    wait: (ms) => {
      waits.push(ms);
      return Promise.resolve();
    },
    newEditId: () => {
      next += 1;
      return `edit-${String(next)}`;
    },
    ...overrides,
  });
};

/**
 * The server's answer to a write: the row with the fields changed and a later stamp.
 *
 * @param row - The row before the write.
 * @param fields - What the write changed.
 * @param updatedAt - When the server wrote it.
 * @returns The answer.
 */
const answerOf = (
  row: SyncIssue,
  fields: Partial<SyncIssue>,
  updatedAt: string
): IssueRead => {
  const { revision: _revision, ...rest } = { ...row, ...fields };
  return { ...rest, updated_at: updatedAt, body: null };
};

/**
 * Lets queued promise callbacks run.
 *
 * @returns Resolves after they have.
 */
const settle = async (): Promise<void> => {
  for (let round = 0; round < 5; round += 1) await Promise.resolve();
};

/**
 * The sent write at an index, failing the test when there is none.
 *
 * @param index - Which write.
 * @returns The write.
 */
const sentAt = (index: number): Sent => {
  const held = sent[index];
  if (held === undefined) throw new Error(`no write ${String(index)} sent`);
  return held;
};

const BASE = syncIssue('e1', 'eng', {
  revision: 1,
  priority: 'low',
  updated_at: '2026-12-20T00:00:00Z',
});

beforeEach(() => {
  mirror = new LocalMirror();
  mirror.apply({ kind: 'issues', upsert: [BASE], remove: [] });
  sent = [];
  notices = [];
  landed = [];
  online = true;
  waits = [];
});

describe('IssueWriter', () => {
  it('shows an edit before the write answers and leaves the stored row alone', async () => {
    const write = writer().write('e1', { priority: 'urgent' });

    expect(mirror.visibleIssue('e1')?.priority).toBe('urgent');
    expect(mirror.issues.get('e1')?.priority).toBe('low');
    await settle();
    expect(sent.map((one) => one.patch)).toEqual([{ priority: 'urgent' }]);

    sentAt(0).answer(
      answerOf(BASE, { priority: 'urgent' }, '2026-12-20T00:01:00Z')
    );
    expect(await write).toMatchObject({ ok: true });
    expect(landed).toEqual(['e1']);
  });

  it('rolls a refused write back to the server row and names the issue in a notice', async () => {
    const write = writer().write('e1', { priority: 'urgent' });
    await settle();

    sentAt(0).fail(
      new ApiError({
        status: 403,
        statusText: 'Forbidden',
        body: { detail: 'You cannot edit this team.' },
        url: '/issues/e1',
        method: 'PATCH',
      })
    );

    expect(await write).toEqual({ ok: false, reason: 'rejected' });
    expect(mirror.visibleIssue('e1')).toEqual(BASE);
    expect(mirror.overlayCount).toBe(0);
    expect(notices).toHaveLength(1);
    expect(notices[0]).toContain('ENG-e1');
    expect(landed).toEqual([]);
  });

  it('keeps a pending edit over a delta for the same issue, then shows the server row', async () => {
    const write = writer().write('e1', { priority: 'urgent' });
    await settle();

    const delta = syncIssue('e1', 'eng', {
      revision: 2,
      priority: 'low',
      title: 'Renamed elsewhere',
      updated_at: '2026-12-20T00:00:30Z',
    });
    mirror.apply({ kind: 'issues', upsert: [delta], remove: [] });
    expect(mirror.visibleIssue('e1')).toMatchObject({
      priority: 'urgent',
      title: 'Renamed elsewhere',
    });

    sentAt(0).answer(
      answerOf(delta, { priority: 'urgent' }, '2026-12-20T00:01:00Z')
    );
    await write;
    expect(mirror.visibleIssue('e1')?.priority).toBe('urgent');

    const caughtUp = syncIssue('e1', 'eng', {
      revision: 3,
      priority: 'urgent',
      title: 'Renamed elsewhere',
      updated_at: '2026-12-20T00:01:00Z',
    });
    mirror.apply({ kind: 'issues', upsert: [caughtUp], remove: [] });
    expect(mirror.overlayCount).toBe(0);
    expect(mirror.visibleIssue('e1')).toEqual(caughtUp);
  });

  it('drops the answer at once when the store already holds a newer row', async () => {
    const write = writer().write('e1', { priority: 'urgent' });
    await settle();
    const newer = syncIssue('e1', 'eng', {
      revision: 4,
      priority: 'high',
      updated_at: '2026-12-20T00:05:00Z',
    });
    mirror.apply({ kind: 'issues', upsert: [newer], remove: [] });

    sentAt(0).answer(
      answerOf(BASE, { priority: 'urgent' }, '2026-12-20T00:01:00Z')
    );
    await write;

    expect(mirror.overlayCount).toBe(0);
    expect(mirror.visibleIssue('e1')?.priority).toBe('high');
  });

  it('retries a dropped request three times with backoff, then rolls back', async () => {
    const write = writer({ retryDelaysMs: [10, 20, 40] }).write('e1', {
      priority: 'urgent',
    });
    for (let attempt = 0; attempt < 4; attempt += 1) {
      await settle();
      sentAt(attempt).fail(
        new ApiNetworkError({ url: '/issues/e1', method: 'PATCH' })
      );
    }

    expect(await write).toEqual({ ok: false, reason: 'unreachable' });
    expect(sent).toHaveLength(4);
    expect(waits).toEqual([10, 20, 40]);
    expect(mirror.visibleIssue('e1')).toEqual(BASE);
    expect(notices[0]).toContain('ENG-e1');
  });

  it('lands a write a retry gets through', async () => {
    const write = writer().write('e1', { priority: 'urgent' });
    await settle();
    sentAt(0).fail(new ApiNetworkError({ url: '/issues/e1', method: 'PATCH' }));
    await settle();
    sentAt(1).answer(
      answerOf(BASE, { priority: 'urgent' }, '2026-12-20T00:01:00Z')
    );

    expect(await write).toMatchObject({ ok: true });
    expect(notices).toEqual([]);
    expect(mirror.visibleIssue('e1')?.priority).toBe('urgent');
  });

  it('refuses an edit while offline, with a notice and no write', async () => {
    online = false;

    expect(await writer().write('e1', { priority: 'urgent' })).toEqual({
      ok: false,
      reason: 'offline',
    });
    expect(sent).toEqual([]);
    expect(mirror.overlayCount).toBe(0);
    expect(notices[0]).toContain('ENG-e1');
  });

  it('refuses an edit once the cap of waiting edits is reached', async () => {
    const capped = writer({ cap: 2 });
    void capped.write('e1', { priority: 'urgent' });
    void capped.write('e1', { priority: 'high' });

    expect(await capped.write('e1', { priority: 'medium' })).toEqual({
      ok: false,
      reason: 'full',
    });
    expect(capped.pendingCount).toBe(2);
    expect(mirror.visibleIssue('e1')?.priority).toBe('high');
    expect(notices).toHaveLength(1);
  });

  it('sends one issue’s edits one after another, in the order they were made', async () => {
    const ordered = writer();
    const first = ordered.write('e1', { priority: 'urgent' });
    const second = ordered.write('e1', { priority: 'high' });
    await settle();
    expect(sent).toHaveLength(1);

    sentAt(0).answer(
      answerOf(BASE, { priority: 'urgent' }, '2026-12-20T00:01:00Z')
    );
    await first;
    expect(mirror.visibleIssue('e1')?.priority).toBe('high');
    await settle();
    expect(sentAt(1).patch).toEqual({ priority: 'high' });
    sentAt(1).answer(
      answerOf(BASE, { priority: 'high' }, '2026-12-20T00:02:00Z')
    );
    await second;
    expect(ordered.pendingCount).toBe(0);
  });

  it('answers unheld for an issue the store does not hold', async () => {
    expect(await writer().write('missing', { priority: 'urgent' })).toEqual({
      ok: false,
      reason: 'unheld',
    });
    expect(notices).toEqual([]);
  });
});
