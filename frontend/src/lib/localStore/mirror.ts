/**
 * The in-memory copy of the local store that every read goes to. The leader
 * tab applies each change here before writing it to IndexedDB, and the other
 * tabs apply the changes the leader broadcasts. An issue write older than the
 * row already held, by revision, is dropped, so a late page or a late
 * broadcast never undoes a newer write.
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
    this.notify();
    return effective;
  }

  /** Forgets everything held. */
  clear(): void {
    this.clearSilently();
    this.notify();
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
