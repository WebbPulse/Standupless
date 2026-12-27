/**
 * Test doubles for the local store: a lock manager that grants one holder at
 * a time per name, broadcast channels that deliver between tabs in memory,
 * and a sync source that serves fixed teams a page at a time and counts every
 * call, so a test can tell a bootstrap from a second one.
 */

import {
  SyncIssueReadSchema,
  SyncReferenceReadSchema,
} from '../api/schemas.generated';
import type { SyncIssuePage, SyncPhase, SyncReference } from '../api/sync';
import type { LockManagerLike } from '../lib/localStore/leader';
import type { SyncSource } from '../lib/localStore/store';
import type { ChannelLike, SyncIssue } from '../lib/localStore/types';
import { ROW_STAMPS, ROW_TIMES } from './apiRows';

/** One request waiting for a lock. */
interface Waiter {
  grant: () => void;
}

/** A lock manager that grants each name to one holder at a time, in request order. */
export class FakeLocks implements LockManagerLike {
  private readonly held = new Set<string>();
  private readonly waiting = new Map<string, Waiter[]>();

  /**
   * Waits for the named lock and holds it while the callback runs.
   *
   * @param name - The lock name.
   * @param options - A signal that gives up waiting.
   * @param callback - Runs while the lock is held.
   * @returns Settles when the lock is released.
   */
  request(
    name: string,
    options: { signal: AbortSignal },
    callback: () => Promise<void>
  ): Promise<unknown> {
    return new Promise((resolve, reject) => {
      if (options.signal.aborted) {
        reject(new DOMException('Aborted', 'AbortError'));
        return;
      }
      const grant = (): void => {
        this.held.add(name);
        callback()
          .finally(() => {
            this.held.delete(name);
            this.waiting.get(name)?.shift()?.grant();
          })
          .then(resolve, reject);
      };
      if (!this.held.has(name)) {
        grant();
        return;
      }
      const waiter: Waiter = { grant };
      const queue = this.waiting.get(name) ?? [];
      queue.push(waiter);
      this.waiting.set(name, queue);
      options.signal.addEventListener(
        'abort',
        () => {
          const index = queue.indexOf(waiter);
          if (index >= 0) queue.splice(index, 1);
          reject(new DOMException('Aborted', 'AbortError'));
        },
        { once: true }
      );
    });
  }

  /**
   * How many requests wait for a lock.
   *
   * @param name - The lock name.
   * @returns The count.
   */
  waitingFor(name: string): number {
    return this.waiting.get(name)?.length ?? 0;
  }
}

/** One open channel end. */
interface ChannelEnd {
  listener: ((data: unknown) => void) | null;
}

/** Broadcast channels that deliver to every other open end of the same name, asynchronously. */
export class ChannelHub {
  private readonly ends = new Map<string, Set<ChannelEnd>>();
  /** Every message posted, by channel name. */
  readonly posted: { name: string; message: unknown }[] = [];

  /**
   * Opens one end of a channel.
   *
   * @param name - The channel name.
   * @returns The end.
   */
  open = (name: string): ChannelLike => {
    const end: ChannelEnd = { listener: null };
    const ends = this.ends.get(name) ?? new Set<ChannelEnd>();
    this.ends.set(name, ends);
    ends.add(end);
    return {
      post: (message) => {
        this.posted.push({ name, message });
        const copy: unknown = JSON.parse(JSON.stringify(message));
        for (const other of ends) {
          if (other === end) continue;
          queueMicrotask(() => other.listener?.(copy));
        }
      },
      listen: (listener) => {
        end.listener = listener;
      },
      close: () => {
        ends.delete(end);
      },
    };
  };
}

/**
 * One issue row as the sync routes serve it.
 *
 * @param id - The issue id.
 * @param teamId - Its team.
 * @param overrides - Any other field.
 * @returns The parsed row.
 */
export const syncIssue = (
  id: string,
  teamId: string,
  overrides: Record<string, unknown> = {}
): SyncIssue =>
  SyncIssueReadSchema.parse({
    ...ROW_STAMPS,
    id,
    key: `${teamId.toUpperCase()}-${id}`,
    number: 1,
    priority: 'none',
    progress: {},
    status_id: `${teamId}-todo`,
    team_id: teamId,
    title: `Issue ${id}`,
    ...overrides,
  });

/**
 * A reference body naming the given teams.
 *
 * @param teamIds - The teams the caller may read.
 * @param etag - The body's tag.
 * @returns The parsed reference body.
 */
export const syncReference = (
  teamIds: readonly string[],
  etag = 'etag-1'
): SyncReference =>
  SyncReferenceReadSchema.parse({
    teams: teamIds.map((id) => ({
      ...ROW_TIMES,
      id,
      name: id,
      key_prefix: id.toUpperCase(),
      estimate_scale: 'off',
    })),
    team_statuses: {},
    workspace_labels: [],
    team_labels: {},
    projects: [],
    milestones: [],
    cycles: [],
    members: [],
    etag,
  });

/** One team's issues as a fake source serves them. */
export interface FakeTeam {
  active: SyncIssue[];
  closed: SyncIssue[];
}

/** A sync source over fixed teams that pages two issues at a time and counts its calls. */
export class FakeSource implements SyncSource {
  /** How many times the reference was read. */
  referenceCalls = 0;
  /** Every page read, as `team:phase:cursor`. */
  readonly pageCalls: string[] = [];

  /**
   * Builds the source.
   *
   * @param teams - Each team's issues, by team id.
   * @param pageSize - How many issues one page carries.
   */
  constructor(
    readonly teams: Record<string, FakeTeam>,
    private readonly pageSize = 2
  ) {}

  /**
   * Serves the reference body.
   *
   * @returns The body naming every team.
   */
  reference(): Promise<SyncReference> {
    this.referenceCalls += 1;
    return Promise.resolve(syncReference(Object.keys(this.teams)));
  }

  /**
   * Serves one page.
   *
   * @param teamId - The team.
   * @param phase - Open or closed work.
   * @param cursor - The offset as a string, or null for the first page.
   * @returns The page; the last one carries the team cursor.
   */
  issuePage(
    teamId: string,
    phase: SyncPhase,
    cursor: string | null
  ): Promise<SyncIssuePage> {
    this.pageCalls.push(`${teamId}:${phase}:${cursor ?? ''}`);
    const rows = this.teams[teamId]?.[phase] ?? [];
    const start = cursor === null ? 0 : Number(cursor);
    const end = start + this.pageSize;
    const last = end >= rows.length;
    return Promise.resolve({
      issues: rows.slice(start, end),
      next_cursor: last ? null : String(end),
      team_cursor: last ? `2026-12-18T00:00:00Z#${teamId}` : null,
    });
  }
}
