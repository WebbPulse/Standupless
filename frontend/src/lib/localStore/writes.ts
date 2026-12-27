/**
 * Issue edits through the local store: an edit shows the moment it is made,
 * laid over the row in the mirror, and is then written through the issue's
 * PATCH route. The server stays authoritative. Its answer replaces the edit
 * until the change feed brings the row at least that new; a refusal takes the
 * edit off and says so in a notice naming the issue; a network failure is
 * retried a few times with backoff before it is taken off the same way.
 *
 * Writes need the network: an edit made offline is refused with a notice, and
 * at most {@link PENDING_WRITE_CAP} edits wait at once. Edits of one issue go
 * to the server one after another, in the order they were made, so the last
 * one made is the last one written. Descriptions are not written here; they
 * keep their own `base_body_version` conflict path.
 */

import { ApiNetworkError, ApiTimeoutError } from '@webbpulse/api-client';
import type { IssueOrderUpdate } from '../../api/issues';
import type { IssueRead } from '../../types/Api';
import { errorMessage } from '../errors';
import type { IssueFields, LocalMirror } from './mirror';

/** The fields of an issue an edit through the store may write: everything but the description. */
export type IssueFieldPatch = Omit<IssueOrderUpdate, 'body'>;

/** Writes one edit and answers the issue as the server now holds it. */
export type SendIssueWrite = (
  issueId: string,
  patch: IssueFieldPatch
) => Promise<IssueRead>;

/** Why an edit was not written. */
export type WriteRefusal =
  'unheld' | 'offline' | 'full' | 'rejected' | 'unreachable';

/** How an edit ended: written, with the server's answer, or taken back. */
export type WriteOutcome =
  { ok: true; issue: IssueRead } | { ok: false; reason: WriteRefusal };

/** The most edits that wait for the server at once. */
export const PENDING_WRITE_CAP = 100;

/** How long to wait before each retry of an edit the network dropped, in milliseconds. */
export const WRITE_RETRY_DELAYS_MS: readonly number[] = [500, 1500, 4500];

/** What an {@link IssueWriter} is built from. */
export interface IssueWriterOptions {
  /** The mirror the edits are laid over. */
  mirror: LocalMirror;
  /** Writes one edit. */
  send: SendIssueWrite;
  /** Whether the server can be reached right now. */
  isOnline: () => boolean;
  /** Shows a notice to the person editing. */
  notify: (message: string) => void;
  /** Called once an edit is written, so the store can catch up with the server. */
  onLanded: (issueId: string) => void;
  /** Waits before a retry. */
  wait?: (ms: number) => Promise<void>;
  /** The wait before each retry; its length is the number of retries. */
  retryDelaysMs?: readonly number[];
  /** The most edits that wait at once. */
  cap?: number;
  /** Makes an edit's id. */
  newEditId?: () => string;
}

/**
 * Waits a while.
 *
 * @param ms - How long, in milliseconds.
 * @returns Resolves once the time has passed.
 */
const sleep = (ms: number): Promise<void> =>
  new Promise((resolve) => {
    setTimeout(resolve, ms);
  });

/**
 * Whether a write failed for want of the network rather than being refused.
 *
 * @param cause - What the write threw.
 * @returns True for a dropped or timed out request.
 */
const isUnreachable = (cause: unknown): boolean =>
  cause instanceof ApiNetworkError || cause instanceof ApiTimeoutError;

/**
 * The server's answer as the fields laid over the row until the store catches up.
 *
 * @param answer - The issue as the write answered it.
 * @returns Its list fields, without the description or the fields an edit never changes.
 */
const answerFields = (
  answer: IssueRead
): IssueFields & { updated_at: string } => {
  const { body: _body, id: _id, team_id: _team, ...fields } = answer;
  return fields;
};

/** Writes issue edits optimistically over a store's mirror. */
export class IssueWriter {
  private readonly options: IssueWriterOptions;
  private readonly queues = new Map<string, Promise<WriteOutcome>>();
  private waiting = 0;

  /**
   * Builds a writer.
   *
   * @param options - What it is built from.
   */
  constructor(options: IssueWriterOptions) {
    this.options = options;
  }

  /** How many edits are waiting for the server. */
  get pendingCount(): number {
    return this.waiting;
  }

  /**
   * Shows an edit at once and writes it.
   *
   * @param issueId - The issue edited.
   * @param patch - The fields to write.
   * @returns How the edit ended; it never rejects.
   */
  write(issueId: string, patch: IssueFieldPatch): Promise<WriteOutcome> {
    const { mirror, notify, isOnline } = this.options;
    const row = mirror.visibleIssue(issueId);
    if (row === undefined) {
      return Promise.resolve({ ok: false, reason: 'unheld' });
    }
    if (!isOnline()) {
      notify(`You are offline, so ${row.key} was not changed.`);
      return Promise.resolve({ ok: false, reason: 'offline' });
    }
    if (this.waiting >= (this.options.cap ?? PENDING_WRITE_CAP)) {
      notify(
        `Too many changes are still saving, so ${row.key} was not changed.`
      );
      return Promise.resolve({ ok: false, reason: 'full' });
    }
    const editId = this.options.newEditId?.() ?? globalThis.crypto.randomUUID();
    this.waiting += 1;
    mirror.overlay(editId, issueId, patch);
    const before = this.queues.get(issueId) ?? Promise.resolve(null);
    const run = before
      .then(() => this.send(editId, issueId, row.key, patch, 0))
      .finally(() => {
        this.waiting -= 1;
        if (this.queues.get(issueId) === run) this.queues.delete(issueId);
      });
    this.queues.set(issueId, run);
    return run;
  }

  /**
   * Sends one edit, retrying while the network drops it.
   *
   * @param editId - The edit.
   * @param issueId - The issue.
   * @param label - The issue's key, for a notice.
   * @param patch - The fields to write.
   * @param attempt - How many retries have run.
   * @returns How the edit ended.
   */
  private async send(
    editId: string,
    issueId: string,
    label: string,
    patch: IssueFieldPatch,
    attempt: number
  ): Promise<WriteOutcome> {
    const { mirror, notify } = this.options;
    try {
      const answer = await this.options.send(issueId, patch);
      mirror.settle(editId, answerFields(answer));
      this.options.onLanded(issueId);
      return { ok: true, issue: answer };
    } catch (cause: unknown) {
      const unreachable = isUnreachable(cause);
      const delay = (this.options.retryDelaysMs ?? WRITE_RETRY_DELAYS_MS)[
        attempt
      ];
      if (unreachable && delay !== undefined) {
        await (this.options.wait ?? sleep)(delay);
        return this.send(editId, issueId, label, patch, attempt + 1);
      }
      mirror.drop(editId);
      notify(
        unreachable
          ? `Could not reach the server, so ${label} was not updated. The change has been undone.`
          : `Could not update ${label}. ${errorMessage(cause, 'The server refused the change.')} The change has been undone.`
      );
      return { ok: false, reason: unreachable ? 'unreachable' : 'rejected' };
    }
  }
}
