/**
 * The in-memory copy of the local store that every read goes to. The leader
 * tab applies each change here before writing it to IndexedDB, and the other
 * tabs apply the changes the leader broadcasts. An issue write older than the
 * row already held, by revision, is dropped, so a late page or a late
 * broadcast never undoes a newer write.
 *
 * Edits this tab has made but the store has not yet caught up with are laid
 * over the rows as overlays, one per edit, in the order they were made. The
 * rows underneath are never changed by an overlay. A pending overlay holds
 * the fields asked for; once the server answers, it holds the server's answer
 * until a row at least that new arrives, and then it goes.
 */

import type { SyncReference } from '../../api/sync';
import type { StoreSnapshot } from './database';
import type {
  BodyEntry,
  StoreChange,
  StoreMeta,
  SyncIssue,
  TeamMeta,
} from './types';

/** The fields of a row an overlay replaces. */
export type IssueFields = Partial<
  Omit<SyncIssue, 'id' | 'team_id' | 'revision'>
>;

/** One edit laid over a row. */
interface Overlay {
  /** The issue edited. */
  issueId: string;
  /** The fields laid over the row. */
  fields: IssueFields;
  /** The `updated_at` the server answered the edit with, or null while it is pending. */
  settledAt: string | null;
}

/** The in-memory copy of one store. */
export class LocalMirror {
  /** The issues held, by id. */
  readonly issues = new Map<string, SyncIssue>();
  /** The cached descriptions held, by key. */
  readonly bodies = new Map<string, BodyEntry>();
  /** What is known about each team, by team id. */
  readonly teams = new Map<string, TeamMeta>();
  /** The reference body, or null before the first bootstrap. */
  reference: SyncReference | null = null;
  /** The bootstrap record, or null before the first bootstrap. */
  meta: StoreMeta | null = null;

  private readonly listeners = new Set<() => void>();
  private readonly overlays = new Map<string, Overlay>();

  /**
   * Replaces everything held with a snapshot read from the database.
   *
   * @param snapshot - What the database holds.
   */
  load(snapshot: StoreSnapshot): void {
    this.clearSilently();
    for (const issue of snapshot.issues) this.issues.set(issue.id, issue);
    for (const body of snapshot.bodies) this.bodies.set(body.key, body);
    for (const team of snapshot.teams) this.teams.set(team.team_id, team);
    this.reference = snapshot.reference;
    this.meta = snapshot.meta;
    this.pruneSettled();
    this.notify();
  }

  /**
   * Applies one change and reports what it actually changed.
   *
   * @param change - The change to apply.
   * @returns The change less any issue write older than the row held.
   */
  apply(change: StoreChange): StoreChange {
    const effective = this.applySilently(change);
    if (change.kind === 'issues') this.pruneSettled();
    this.notify();
    return effective;
  }

  /** Forgets everything held, edits laid over the rows included. */
  clear(): void {
    this.clearSilently();
    this.overlays.clear();
    this.notify();
  }

  /**
   * Lays an edit over a row until it is settled or dropped.
   *
   * @param editId - The edit's own id.
   * @param issueId - The issue edited.
   * @param fields - The fields asked for.
   */
  overlay(editId: string, issueId: string, fields: IssueFields): void {
    this.overlays.set(editId, { issueId, fields, settledAt: null });
    this.notify();
  }

  /**
   * Replaces a pending edit with the server's answer, which stays laid over
   * the row until the store holds a row at least as new.
   *
   * @param editId - The edit.
   * @param answer - The row as the server answered the write.
   */
  settle(editId: string, answer: IssueFields & { updated_at: string }): void {
    const held = this.overlays.get(editId);
    if (held === undefined) return;
    this.overlays.set(editId, {
      issueId: held.issueId,
      fields: answer,
      settledAt: answer.updated_at,
    });
    this.pruneSettled();
    this.notify();
  }

  /**
   * Takes an edit off its row, so the row shows as the server holds it.
   *
   * @param editId - The edit.
   */
  drop(editId: string): void {
    if (this.overlays.delete(editId)) this.notify();
  }

  /** How many edits are laid over rows. */
  get overlayCount(): number {
    return this.overlays.size;
  }

  /**
   * An issue as this tab shows it: the row held with every edit laid over it.
   *
   * @param id - The issue.
   * @returns The row, or undefined when the store does not hold it.
   */
  visibleIssue(id: string): SyncIssue | undefined {
    const row = this.issues.get(id);
    return row === undefined ? undefined : this.laidOver(row);
  }

  /**
   * The issues held for one team as this tab shows them.
   *
   * @param teamId - The team.
   * @returns Its issues with every edit laid over them, in no particular order.
   */
  visibleIssuesOfTeam(teamId: string): SyncIssue[] {
    const rows = this.issuesOfTeam(teamId);
    return this.overlays.size === 0
      ? rows
      : rows.map((row) => this.laidOver(row));
  }

  /**
   * The issues held for one team.
   *
   * @param teamId - The team.
   * @returns Its issues, in no particular order.
   */
  issuesOfTeam(teamId: string): SyncIssue[] {
    return [...this.issues.values()].filter(
      (issue) => issue.team_id === teamId
    );
  }

  /**
   * Calls the listener after every change.
   *
   * @param listener - Called with no arguments.
   * @returns Stops the calls.
   */
  subscribe(listener: () => void): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  /**
   * Applies one change without telling the listeners.
   *
   * @param change - The change to apply.
   * @returns What it actually changed.
   */
  private applySilently(change: StoreChange): StoreChange {
    switch (change.kind) {
      case 'issues': {
        for (const id of change.remove) this.issues.delete(id);
        const upsert = change.upsert.filter((issue) => {
          const held = this.issues.get(issue.id);
          return held === undefined || issue.revision >= held.revision;
        });
        for (const issue of upsert) this.issues.set(issue.id, issue);
        return { kind: 'issues', upsert, remove: change.remove };
      }
      case 'reference':
        this.reference = change.reference;
        return change;
      case 'teams':
        for (const id of change.remove) this.teams.delete(id);
        this.dropBodiesOfTeams(new Set(change.remove));
        for (const team of change.upsert) this.teams.set(team.team_id, team);
        return change;
      case 'bodies':
        for (const key of change.remove) this.bodies.delete(key);
        for (const body of change.upsert) this.bodies.set(body.key, body);
        return change;
      case 'meta':
        this.meta = change.meta;
        return change;
    }
  }

  /**
   * Forgets every cached description of the teams removed, including one only
   * this tab holds, which no broadcast names.
   *
   * @param teamIds - The teams removed.
   */
  private dropBodiesOfTeams(teamIds: ReadonlySet<string>): void {
    if (teamIds.size === 0) return;
    for (const [key, body] of this.bodies) {
      if (teamIds.has(body.team_id)) this.bodies.delete(key);
    }
  }

  /**
   * A row with every edit of it laid over, oldest first.
   *
   * @param row - The row held.
   * @returns The row shown.
   */
  private laidOver(row: SyncIssue): SyncIssue {
    let shown = row;
    for (const overlay of this.overlays.values()) {
      if (overlay.issueId === row.id) shown = { ...shown, ...overlay.fields };
    }
    return shown;
  }

  /** Drops each settled edit whose row the store now holds at least as new, or no longer holds. */
  private pruneSettled(): void {
    for (const [editId, overlay] of this.overlays) {
      if (overlay.settledAt === null) continue;
      const row = this.issues.get(overlay.issueId);
      if (row === undefined || row.updated_at >= overlay.settledAt) {
        this.overlays.delete(editId);
      }
    }
  }

  /** Forgets everything held without telling the listeners. */
  private clearSilently(): void {
    this.issues.clear();
    this.bodies.clear();
    this.teams.clear();
    this.reference = null;
    this.meta = null;
  }

  /** Tells every listener something changed. */
  private notify(): void {
    for (const listener of this.listeners) listener();
  }
}
