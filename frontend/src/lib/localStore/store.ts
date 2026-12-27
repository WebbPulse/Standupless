/**
 * The local store: one person's copy of one workspace on this device, read
 * from an in-memory mirror and persisted in IndexedDB.
 *
 * One tab leads. It holds the election lock, is the only tab that writes the
 * database and calls the sync routes, and broadcasts every change it applies.
 * The other tabs apply those broadcasts to their own mirror. When the leader
 * closes, the lock passes to another tab, which reads the database afresh and
 * carries on from the cursors already stored, so nothing is bootstrapped twice.
 *
 * A bootstrap reads the reference data, then every visible team's open work.
 * A team's closed work is read only when a view asks for it. After that the
 * leader keeps the store current from the workspace change feed, pulled by
 * per-team cursor whenever a realtime notice, a reconnect, a return to the
 * page or a fallback timer asks, and applied in one transaction. A sign out
 * wipe on any tab closes the store in every tab.
 *
 * Issue edits go through {@link LocalStore.writeIssue}: the tab that makes an
 * edit lays it over its own mirror at once, writes it, and once it is written
 * asks the leader to pull, so every tab converges on the server's row.
 */

import type {
  SyncChanges,
  SyncChangesRequest,
  SyncIssuePage,
  SyncPhase,
  SyncReference,
} from '../../api/sync';
import {
  openLocalDatabase,
  type LocalDatabase,
  type StoreWrite,
} from './database';
import { LOCAL_STORE_BUDGET_BYTES, planEviction } from './eviction';
import { electLeader, type Leadership, type LockManagerLike } from './leader';
import { LocalMirror } from './mirror';
import { ChangePuller, type PullTriggers } from './puller';
import {
  LOCAL_STORE_SCHEMA_VERSION,
  LOCAL_STORE_WIPE_CHANNEL,
  changeChannelName,
  leaderLockName,
  localStoreName,
} from './names';
import {
  StoreMessageSchema,
  WipeMessageSchema,
  type BodyEntry,
  type ChannelLike,
  type Holds,
  type OpenChannel,
  type StoreChange,
  type StoreMeta,
  type SyncIssue,
  type TeamMeta,
} from './types';
import {
  discardOtherUsers,
  discardStaleVersions,
  registerLocalStore,
} from './wipe';
import {
  IssueWriter,
  type IssueFieldPatch,
  type SendIssueWrite,
  type WriteOutcome,
} from './writes';

/** Where a store reads the workspace from. */
export interface SyncSource {
  /**
   * Reads the reference body.
   *
   * @param signal - Aborted when this tab stops leading.
   * @returns The reference body.
   */
  reference(signal: AbortSignal): Promise<SyncReference>;
  /**
   * Reads one page of one team's issues.
   *
   * @param teamId - The team.
   * @param phase - Open or closed work.
   * @param cursor - The previous page's cursor, or null for the first.
   * @param signal - Aborted when this tab stops leading.
   * @returns The page.
   */
  issuePage(
    teamId: string,
    phase: SyncPhase,
    cursor: string | null,
    signal: AbortSignal
  ): Promise<SyncIssuePage>;
  /**
   * Pulls what changed in each team since the cursors held.
   *
   * @param request - The cursor per team and the reference tag held.
   * @param signal - Aborted when this tab stops leading.
   * @returns Each team's changes, the team set diff, and the reference when it moved.
   */
  changes(
    request: SyncChangesRequest,
    signal: AbortSignal
  ): Promise<SyncChanges>;
}

/** What a store is built from. */
export interface LocalStoreOptions {
  /** The signed in person. */
  userId: string;
  /** The workspace copied. */
  workspaceId: string;
  /** The IndexedDB factory. */
  factory: IDBFactory;
  /** The lock manager the leader is elected through, or null where there is none. */
  locks: LockManagerLike | null;
  /** Opens a channel to the other tabs. */
  openChannel: OpenChannel;
  /** Where the workspace is read from. */
  source: SyncSource;
  /** Asks the browser to keep the store through storage pressure, once. */
  persist?: () => Promise<boolean>;
  /** The clock, in milliseconds. */
  now?: () => number;
  /** The budget the store evicts down to, in bytes. */
  budgetBytes?: number;
  /** This tab's id among the store's tabs. */
  tabId?: string;
  /** How many teams bootstrap at once. */
  bootstrapConcurrency?: number;
  /** What asks the leader to pull the change feed; left out, it pulls only when told to. */
  triggers?: PullTriggers;
  /** How issue edits are written; left out, the store takes no edits. */
  writes?: IssueWriteTransport;
}

/** How a store writes issue edits and tells the person when one is taken back. */
export interface IssueWriteTransport {
  /** Writes one edit through the issue's PATCH route. */
  send: SendIssueWrite;
  /** Whether the server can be reached right now. */
  isOnline: () => boolean;
  /** Shows a notice to the person editing. */
  notify: (message: string) => void;
  /** Waits before a retry; left out, a real timer. */
  wait?: (ms: number) => Promise<void>;
}

/** The bootstrap record of a store that has never bootstrapped. */
const EMPTY_META: StoreMeta = {
  last_bootstrap_at: null,
  reference_etag: '',
  access: [],
  persist_requested: false,
};

/** How many teams bootstrap at once unless told otherwise. */
const DEFAULT_BOOTSTRAP_CONCURRENCY = 4;

/**
 * Turns a change into the database write that persists it.
 *
 * @param change - The change applied to the mirror.
 * @returns The write.
 */
const writeOf = (change: StoreChange): StoreWrite => {
  switch (change.kind) {
    case 'issues':
      return { putIssues: change.upsert, deleteIssueIds: change.remove };
    case 'reference':
      return { reference: change.reference };
    case 'teams':
      return { putTeams: change.upsert, deleteTeamIds: change.remove };
    case 'bodies':
      return { putBodies: change.upsert, deleteBodyKeys: change.remove };
    case 'meta':
      return { meta: change.meta };
  }
};

/**
 * Folds changes into one database write, so a pull lands in one transaction.
 * The changes must not overlap: deletes run before puts within the write.
 *
 * @param changes - The changes applied to the mirror, in order.
 * @returns The write.
 */
const mergeWrites = (changes: readonly StoreChange[]): StoreWrite => {
  const putIssues: SyncIssue[] = [];
  const deleteIssueIds: string[] = [];
  const putTeams: TeamMeta[] = [];
  const deleteTeamIds: string[] = [];
  const putBodies: BodyEntry[] = [];
  const deleteBodyKeys: string[] = [];
  let reference: SyncReference | undefined;
  let meta: StoreMeta | undefined;
  for (const change of changes) {
    switch (change.kind) {
      case 'issues':
        putIssues.push(...change.upsert);
        deleteIssueIds.push(...change.remove);
        break;
      case 'teams':
        putTeams.push(...change.upsert);
        deleteTeamIds.push(...change.remove);
        break;
      case 'bodies':
        putBodies.push(...change.upsert);
        deleteBodyKeys.push(...change.remove);
        break;
      case 'reference':
        reference = change.reference;
        break;
      case 'meta':
        meta = change.meta;
        break;
    }
  }
  return {
    putIssues,
    deleteIssueIds,
    putTeams,
    deleteTeamIds,
    putBodies,
    deleteBodyKeys,
    ...(reference === undefined ? {} : { reference }),
    ...(meta === undefined ? {} : { meta }),
  };
};

/**
 * Runs a task for each item, a few at a time.
 *
 * @param items - The items.
 * @param size - How many run at once.
 * @param run - The task.
 * @returns Resolves when every task has.
 */
const runPool = async <T>(
  items: readonly T[],
  size: number,
  run: (item: T) => Promise<void>
): Promise<void> => {
  const queue = [...items];
  const worker = async (): Promise<void> => {
    const item = queue.shift();
    if (item === undefined) return;
    await run(item);
    await worker();
  };
  await Promise.all(
    Array.from({ length: Math.min(size, queue.length) }, worker)
  );
};

/** One tab's handle on one person's copy of one workspace. */
export class LocalStore {
  /** The in-memory copy every read goes to. */
  readonly mirror = new LocalMirror();

  private readonly options: LocalStoreOptions;
  private readonly tabId: string;
  private readonly now: () => number;
  private db: LocalDatabase | null = null;
  private leadership: Leadership | null = null;
  private leadSignal: AbortSignal | null = null;
  private changes: ChannelLike | null = null;
  private wipe: ChannelLike | null = null;
  private closed = false;
  private work: Promise<void> = Promise.resolve();
  private nextHold = 0;
  private readonly localHolds = new Map<number, Holds>();
  private readonly remoteHolds = new Map<string, Holds>();
  private readonly closedLoads = new Map<string, Promise<void>>();
  private puller: ChangePuller | null = null;
  private pulling: Promise<void> = Promise.resolve();
  private readonly writer: IssueWriter | null;

  /**
   * Builds a store; nothing is opened until {@link LocalStore.start}.
   *
   * @param options - What the store is built from.
   */
  constructor(options: LocalStoreOptions) {
    this.options = options;
    this.tabId = options.tabId ?? globalThis.crypto.randomUUID();
    this.now = options.now ?? Date.now;
    const writes = options.writes;
    this.writer =
      writes === undefined
        ? null
        : new IssueWriter({
            mirror: this.mirror,
            send: writes.send,
            isOnline: writes.isOnline,
            notify: writes.notify,
            onLanded: (issueId) => {
              this.landed(issueId);
            },
            ...(writes.wait === undefined ? {} : { wait: writes.wait }),
          });
  }

  /** True while this tab is the leader. */
  get leading(): boolean {
    return this.leadership?.leading === true;
  }

  /** The database this store is kept in. */
  get databaseName(): string {
    return localStoreName(this.options.userId, this.options.workspaceId);
  }

  /**
   * Opens the store: deletes every other person's database and any database
   * of an older schema, loads the mirror from the database, starts listening
   * to the other tabs, and joins the leader election.
   *
   * @returns Resolves once the mirror is loaded.
   * @throws DOMException when the browser refuses to open the database.
   */
  async start(): Promise<void> {
    const { factory, userId, workspaceId } = this.options;
    await discardOtherUsers(factory, userId);
    await discardStaleVersions(
      factory,
      userId,
      workspaceId,
      LOCAL_STORE_SCHEMA_VERSION
    );
    if (this.closed) return;
    registerLocalStore(this.databaseName);
    const db = await openLocalDatabase(factory, this.databaseName);
    if (this.closed) {
      db.close();
      return;
    }
    this.db = db;
    this.mirror.load(await db.read());

    this.wipe = this.options.openChannel(LOCAL_STORE_WIPE_CHANNEL);
    this.wipe.listen((data) => {
      if (WipeMessageSchema.safeParse(data).success) {
        this.close();
        this.mirror.clear();
      }
    });
    this.changes = this.options.openChannel(
      changeChannelName(userId, workspaceId)
    );
    this.changes.listen((data) => {
      this.receive(data);
    });
    this.leadership = electLeader(
      this.options.locks,
      leaderLockName(userId, workspaceId),
      (signal) => {
        this.leadSignal = signal;
        this.work = this.lead(signal);
      }
    );
  }

  /**
   * Resolves once the leader's current bootstrap or load has settled.
   *
   * @returns Resolves when the store is idle.
   */
  async whenIdle(): Promise<void> {
    await this.work;
    await this.pulling;
  }

  /**
   * Pulls the change feed once and applies it, as leader. Pulls never overlap:
   * one asked for while another runs starts after it.
   *
   * @returns Resolves once the pull is applied, or at once in another tab.
   */
  pull(): Promise<void> {
    const signal = this.leadSignal;
    if (!this.leading || signal === null || signal.aborted) {
      return Promise.resolve();
    }
    const run = this.pulling
      .then(() => this.pullChanges(signal))
      .catch(() => undefined);
    this.pulling = run;
    return run;
  }

  /**
   * Whether {@link LocalStore.writeIssue} takes an edit of this issue now.
   *
   * @param issueId - The issue.
   * @returns True while the store is open, takes edits, and holds the issue.
   */
  holdsIssue(issueId: string): boolean {
    return (
      this.writer !== null && !this.closed && this.mirror.issues.has(issueId)
    );
  }

  /**
   * Edits an issue the store holds: the edit shows at once in this tab's
   * reads, is written through the issue's PATCH route, and is taken back with
   * a notice when the server refuses it or cannot be reached.
   *
   * @param issueId - The issue.
   * @param patch - The fields to write; never the description.
   * @returns How the edit ended; `unheld` when the store does not hold the
   *   issue or takes no edits, so the caller writes it some other way.
   */
  writeIssue(issueId: string, patch: IssueFieldPatch): Promise<WriteOutcome> {
    if (this.writer === null || this.closed) {
      return Promise.resolve({ ok: false, reason: 'unheld' });
    }
    return this.writer.write(issueId, patch);
  }

  /**
   * Asks for a team's closed issues, which a bootstrap leaves out. The leader
   * reads them; any other tab asks the leader.
   *
   * @param teamId - The team a view needs closed work for.
   * @returns Resolves once the leader has them, or at once in another tab.
   */
  requestClosed(teamId: string): Promise<void> {
    if (!this.leading) {
      this.changes?.post({ type: 'request-closed', team_id: teamId });
      return Promise.resolve();
    }
    return this.loadClosed(teamId);
  }

  /**
   * Keeps teams and issues a view shows from being evicted until released.
   *
   * @param holds - The teams and issues held.
   * @returns Releases the hold.
   */
  hold(holds: Holds): () => void {
    const token = this.nextHold;
    this.nextHold += 1;
    this.localHolds.set(token, holds);
    this.announceHolds();
    return () => {
      this.localHolds.delete(token);
      this.announceHolds();
    };
  }

  /**
   * Caches an issue's description. The leader writes it; another tab keeps
   * it in memory and hands it to the leader to write.
   *
   * @param id - The issue.
   * @param bodyVersion - The body version it was read at.
   * @param body - The description.
   * @returns Resolves once the leader has written it, or at once in another tab.
   */
  rememberBody(id: string, bodyVersion: string, body: string): Promise<void> {
    const entry: BodyEntry = {
      key: `${id}:${bodyVersion}`,
      id,
      body_version: bodyVersion,
      body,
      last_read_at: this.now(),
    };
    if (this.leading) {
      return this.commit({ kind: 'bodies', upsert: [entry], remove: [] });
    }
    this.mirror.apply({ kind: 'bodies', upsert: [entry], remove: [] });
    this.changes?.post({ type: 'propose-bodies', upsert: [entry] });
    return Promise.resolve();
  }

  /**
   * A cached description.
   *
   * @param id - The issue.
   * @param bodyVersion - The body version wanted.
   * @returns The description, or null when it is not cached at that version.
   */
  readBody(id: string, bodyVersion: string): string | null {
    return this.mirror.bodies.get(`${id}:${bodyVersion}`)?.body ?? null;
  }

  /**
   * Catches the store up with an edit this tab wrote: the leader pulls the
   * change feed, and any other tab asks it to.
   *
   * @param issueId - The issue written.
   */
  private landed(issueId: string): void {
    if (this.closed) return;
    if (this.leading) {
      void this.pull();
      return;
    }
    this.changes?.post({ type: 'written', issue_ids: [issueId] });
  }

  /** Gives up leadership, stops listening and closes the database. */
  close(): void {
    if (this.closed) return;
    this.localHolds.clear();
    this.announceHolds();
    this.closed = true;
    this.puller?.stop();
    this.puller = null;
    this.leadership?.stop();
    this.leadership = null;
    this.changes?.close();
    this.changes = null;
    this.wipe?.close();
    this.wipe = null;
    this.db?.close();
    this.db = null;
  }

  /**
   * Runs while this tab leads: reloads the mirror from the database, asks
   * for persistent storage once, bootstraps what is missing and fits the budget.
   *
   * @param signal - Aborted when this tab stops leading.
   * @returns Resolves when the work settles; a failure is left for the next leader or reload.
   */
  private async lead(signal: AbortSignal): Promise<void> {
    const db = this.db;
    if (db === null) return;
    try {
      this.mirror.load(await db.read());
      this.changes?.post({ type: 'leader' });
      await this.requestPersistence();
      await this.bootstrap(signal);
      await this.enforceBudget();
    } catch {
      void 0;
    }
    this.startPulling(signal);
  }

  /**
   * Starts the change pulls this tab runs while it leads, and stops them when it stops leading.
   *
   * @param signal - Aborted when this tab stops leading.
   */
  private startPulling(signal: AbortSignal): void {
    const triggers = this.options.triggers;
    if (triggers === undefined || signal.aborted || this.closed) return;
    const puller = new ChangePuller(() => this.pull(), triggers, this.now);
    this.puller = puller;
    signal.addEventListener(
      'abort',
      () => {
        puller.stop();
        if (this.puller === puller) this.puller = null;
      },
      { once: true }
    );
    puller.start();
  }

  /**
   * Pulls the change feed by the cursors held and applies the answer: rows at
   * a higher revision replace the ones held, removed rows go, a team no longer
   * readable is purged with its cursor, a new team is bootstrapped, and a team
   * the feed cannot carry forward is bootstrapped again on its own.
   *
   * @param signal - Aborted when this tab stops leading.
   */
  private async pullChanges(signal: AbortSignal): Promise<void> {
    const cursors: Record<string, string> = {};
    for (const team of this.mirror.teams.values()) {
      if (team.cursor !== null) cursors[team.team_id] = team.cursor;
    }
    const meta = this.mirror.meta ?? EMPTY_META;
    const request: SyncChangesRequest =
      meta.reference_etag === ''
        ? { cursors }
        : { cursors, reference_etag: meta.reference_etag };
    const answer = await this.options.source.changes(request, signal);
    if (signal.aborted || this.closed) return;

    const removedTeams = new Set(answer.teams_removed);
    const remove = new Set<string>();
    const upsert = new Map<string, SyncIssue>();
    const teams: TeamMeta[] = [];
    const rebootstrap = new Set(answer.teams_added);
    const purged = new Set<string>();
    for (const issue of this.mirror.issues.values()) {
      if (removedTeams.has(issue.team_id)) purged.add(issue.id);
    }
    for (const id of purged) remove.add(id);
    const purgedBodyKeys: string[] = [];
    for (const entry of this.mirror.bodies.values()) {
      if (purged.has(entry.id)) purgedBodyKeys.push(entry.key);
    }
    for (const change of answer.teams) {
      if (removedTeams.has(change.team_id)) continue;
      if (change.resync_required) {
        rebootstrap.add(change.team_id);
        continue;
      }
      for (const id of change.removed_ids) remove.add(id);
      for (const issue of change.issues) {
        const held = upsert.get(issue.id) ?? this.mirror.issues.get(issue.id);
        if (held !== undefined && issue.revision <= held.revision) continue;
        upsert.set(issue.id, issue);
      }
      const held = this.mirror.teams.get(change.team_id);
      teams.push({
        team_id: change.team_id,
        cursor: change.cursor,
        completeness: held?.completeness ?? 'active',
        last_viewed_at: held?.last_viewed_at ?? 0,
      });
    }
    for (const id of upsert.keys()) remove.delete(id);

    const changes: StoreChange[] = [];
    if (answer.reference !== null) {
      changes.push({ kind: 'reference', reference: answer.reference });
    }
    if (remove.size > 0 || upsert.size > 0) {
      changes.push({
        kind: 'issues',
        upsert: [...upsert.values()],
        remove: [...remove],
      });
    }
    if (teams.length > 0 || removedTeams.size > 0) {
      changes.push({ kind: 'teams', upsert: teams, remove: [...removedTeams] });
    }
    if (purgedBodyKeys.length > 0) {
      changes.push({ kind: 'bodies', upsert: [], remove: purgedBodyKeys });
    }
    const access = [
      ...new Set([
        ...meta.access.filter((id) => !removedTeams.has(id)),
        ...answer.teams_added,
      ]),
    ];
    const etag = answer.reference?.etag ?? meta.reference_etag;
    if (
      etag !== meta.reference_etag ||
      access.length !== meta.access.length ||
      access.some((id, index) => meta.access[index] !== id)
    ) {
      changes.push({
        kind: 'meta',
        meta: { ...meta, reference_etag: etag, access },
      });
    }
    await this.commitAll(changes);

    await runPool(
      [...rebootstrap].filter((id) => !removedTeams.has(id)),
      this.options.bootstrapConcurrency ?? DEFAULT_BOOTSTRAP_CONCURRENCY,
      (teamId) => this.rebootstrapTeam(teamId, signal)
    );
  }

  /**
   * Reads a team's open work afresh and replaces every row of it the store
   * holds in one transaction, so rows the gap removed go too. Its closed work
   * is dropped, and read again when a view next asks for it.
   *
   * @param teamId - The team.
   * @param signal - Aborted when this tab stops leading.
   */
  private async rebootstrapTeam(
    teamId: string,
    signal: AbortSignal
  ): Promise<void> {
    const { issues, teamCursor } = await this.readPhase(
      teamId,
      'active',
      null,
      signal
    );
    if (signal.aborted || this.closed) return;
    const fresh = new Set(issues.map((issue) => issue.id));
    const stale = this.mirror
      .issuesOfTeam(teamId)
      .filter((issue) => !fresh.has(issue.id))
      .map((issue) => issue.id);
    const held = this.mirror.teams.get(teamId);
    await this.commitAll([
      { kind: 'issues', upsert: issues, remove: stale },
      {
        kind: 'teams',
        upsert: [
          {
            team_id: teamId,
            cursor: teamCursor,
            completeness: 'active',
            last_viewed_at: held?.last_viewed_at ?? 0,
          },
        ],
        remove: [],
      },
    ]);
  }

  /**
   * Reads one page and every page after it without storing them.
   *
   * @param teamId - The team.
   * @param phase - Open or closed work.
   * @param cursor - The page to read, or null for the first.
   * @param signal - Aborted when this tab stops leading.
   * @returns The rows and the team's change feed cursor from the last page.
   */
  private async readPhase(
    teamId: string,
    phase: SyncPhase,
    cursor: string | null,
    signal: AbortSignal
  ): Promise<{ issues: SyncIssue[]; teamCursor: string | null }> {
    const page = await this.options.source.issuePage(
      teamId,
      phase,
      cursor,
      signal
    );
    if (signal.aborted || page.next_cursor === null) {
      return { issues: page.issues, teamCursor: page.team_cursor };
    }
    const rest = await this.readPhase(teamId, phase, page.next_cursor, signal);
    return {
      issues: [...page.issues, ...rest.issues],
      teamCursor: rest.teamCursor ?? page.team_cursor,
    };
  }

  /** Asks the browser to keep the store through storage pressure, the first time any tab leads. */
  private async requestPersistence(): Promise<void> {
    const meta = this.mirror.meta ?? EMPTY_META;
    if (meta.persist_requested || this.options.persist === undefined) return;
    await this.options.persist().catch(() => false);
    await this.commit({
      kind: 'meta',
      meta: { ...meta, persist_requested: true },
    });
  }

  /**
   * Reads the reference data and every visible team's open work that the
   * database does not already hold a cursor for. A store whose last bootstrap
   * finished is left to the change feed.
   *
   * @param signal - Aborted when this tab stops leading.
   */
  private async bootstrap(signal: AbortSignal): Promise<void> {
    const meta = this.mirror.meta;
    if (
      meta?.last_bootstrap_at !== null &&
      meta?.last_bootstrap_at !== undefined &&
      meta.access.every((id) => this.mirror.teams.get(id)?.cursor != null)
    ) {
      return;
    }
    const reference = await this.options.source.reference(signal);
    if (signal.aborted) return;
    await this.commit({ kind: 'reference', reference });
    const access = reference.teams.map((team) => team.id);
    const gone = [...this.mirror.teams.keys()].filter(
      (id) => !access.includes(id)
    );
    if (gone.length > 0) {
      const removed = [...this.mirror.issues.values()]
        .filter((issue) => gone.includes(issue.team_id))
        .map((issue) => issue.id);
      await this.commit({ kind: 'issues', upsert: [], remove: removed });
      await this.commit({ kind: 'teams', upsert: [], remove: gone });
    }
    const pending = access.filter(
      (id) => this.mirror.teams.get(id)?.cursor == null
    );
    await runPool(
      pending,
      this.options.bootstrapConcurrency ?? DEFAULT_BOOTSTRAP_CONCURRENCY,
      (teamId) => this.loadPhase(teamId, 'active', signal, null)
    );
    if (signal.aborted) return;
    await this.commit({
      kind: 'meta',
      meta: {
        ...(this.mirror.meta ?? EMPTY_META),
        last_bootstrap_at: this.now(),
        reference_etag: reference.etag,
        access,
      },
    });
  }

  /**
   * Reads a team's closed work, once, as leader.
   *
   * @param teamId - The team.
   * @returns Resolves once it is stored.
   */
  private loadClosed(teamId: string): Promise<void> {
    const signal = this.leadSignal;
    if (signal === null || signal.aborted) return Promise.resolve();
    const running = this.closedLoads.get(teamId);
    if (running !== undefined) return running;
    const team = this.mirror.teams.get(teamId);
    const viewedAt = this.now();
    const load =
      team?.completeness === 'full'
        ? this.commit({
            kind: 'teams',
            upsert: [{ ...team, last_viewed_at: viewedAt }],
            remove: [],
          })
        : this.loadPhase(teamId, 'closed', signal, viewedAt).then(() =>
            this.enforceBudget()
          );
    const settled = load
      .catch(() => undefined)
      .finally(() => {
        this.closedLoads.delete(teamId);
      });
    this.closedLoads.set(teamId, settled);
    return settled;
  }

  /**
   * Reads every page of one half of a team's issues, then records the team's cursor and completeness.
   *
   * @param teamId - The team.
   * @param phase - Open or closed work.
   * @param signal - Aborted when this tab stops leading.
   * @param viewedAt - When a view asked for the team, or null for a bootstrap.
   */
  private async loadPhase(
    teamId: string,
    phase: SyncPhase,
    signal: AbortSignal,
    viewedAt: number | null
  ): Promise<void> {
    const teamCursor = await this.loadPages(teamId, phase, null, null, signal);
    if (signal.aborted) return;
    const held = this.mirror.teams.get(teamId);
    const team: TeamMeta = {
      team_id: teamId,
      cursor: held?.cursor ?? teamCursor,
      completeness:
        phase === 'closed' ? 'full' : (held?.completeness ?? 'active'),
      last_viewed_at: viewedAt ?? held?.last_viewed_at ?? 0,
    };
    await this.commit({ kind: 'teams', upsert: [team], remove: [] });
  }

  /**
   * Reads one page and every page after it.
   *
   * @param teamId - The team.
   * @param phase - Open or closed work.
   * @param cursor - The page to read, or null for the first.
   * @param teamCursor - The change feed cursor seen so far.
   * @param signal - Aborted when this tab stops leading.
   * @returns The team's change feed cursor from the last page, or null when none came.
   */
  private async loadPages(
    teamId: string,
    phase: SyncPhase,
    cursor: string | null,
    teamCursor: string | null,
    signal: AbortSignal
  ): Promise<string | null> {
    const page = await this.options.source.issuePage(
      teamId,
      phase,
      cursor,
      signal
    );
    if (signal.aborted) return null;
    if (page.issues.length > 0) {
      await this.commit({ kind: 'issues', upsert: page.issues, remove: [] });
    }
    const seen = page.team_cursor ?? teamCursor;
    return page.next_cursor === null
      ? seen
      : this.loadPages(teamId, phase, page.next_cursor, seen, signal);
  }

  /** Drops closed work, then cached descriptions, until the store fits its budget. */
  private async enforceBudget(): Promise<void> {
    const heldTeamIds = new Set<string>();
    const heldIssueIds = new Set<string>();
    for (const holds of [
      ...this.localHolds.values(),
      ...this.remoteHolds.values(),
    ]) {
      for (const id of holds.team_ids) heldTeamIds.add(id);
      for (const id of holds.issue_ids) heldIssueIds.add(id);
    }
    const plan = planEviction({
      budgetBytes: this.options.budgetBytes ?? LOCAL_STORE_BUDGET_BYTES,
      issues: this.mirror.issues.values(),
      bodies: this.mirror.bodies.values(),
      teams: this.mirror.teams.values(),
      heldTeamIds,
      heldIssueIds,
    });
    if (plan.issueIds.length > 0) {
      await this.commit({ kind: 'issues', upsert: [], remove: plan.issueIds });
    }
    const fallen = plan.closedTeamIds.flatMap((id) => {
      const team = this.mirror.teams.get(id);
      return team === undefined
        ? []
        : [{ ...team, completeness: 'active' as const }];
    });
    if (fallen.length > 0) {
      await this.commit({ kind: 'teams', upsert: fallen, remove: [] });
    }
    if (plan.bodyKeys.length > 0) {
      await this.commit({ kind: 'bodies', upsert: [], remove: plan.bodyKeys });
    }
  }

  /**
   * Applies a change to the mirror, writes it to the database and tells the other tabs.
   *
   * @param change - The change.
   * @returns Resolves once it is written.
   * @throws DOMException when the write fails.
   */
  private async commit(change: StoreChange): Promise<void> {
    const db = this.db;
    if (db === null || this.closed) return;
    const effective = this.mirror.apply(change);
    await db.write(writeOf(effective));
    this.changes?.post({ type: 'change', change: effective });
  }

  /**
   * Applies changes to the mirror, writes them in one transaction and tells the other tabs.
   *
   * @param changes - The changes, which must not overlap.
   * @returns Resolves once they are written.
   * @throws DOMException when the write fails.
   */
  private async commitAll(changes: readonly StoreChange[]): Promise<void> {
    const db = this.db;
    if (db === null || this.closed || changes.length === 0) return;
    const effective = changes.map((change) => this.mirror.apply(change));
    await db.write(mergeWrites(effective));
    for (const change of effective) {
      this.changes?.post({ type: 'change', change });
    }
  }

  /**
   * Handles one message from another tab, ignoring anything that does not parse.
   *
   * @param data - The message as received.
   */
  private receive(data: unknown): void {
    const parsed = StoreMessageSchema.safeParse(data);
    if (!parsed.success || this.closed) return;
    const message = parsed.data;
    switch (message.type) {
      case 'change':
        if (!this.leading) this.mirror.apply(message.change);
        return;
      case 'request-closed':
        if (this.leading) void this.loadClosed(message.team_id);
        return;
      case 'propose-bodies':
        if (this.leading) {
          void this.commit({
            kind: 'bodies',
            upsert: message.upsert,
            remove: [],
          }).catch(() => undefined);
        }
        return;
      case 'holds':
        if (
          message.holds.team_ids.length === 0 &&
          message.holds.issue_ids.length === 0
        ) {
          this.remoteHolds.delete(message.tab_id);
        } else {
          this.remoteHolds.set(message.tab_id, message.holds);
        }
        return;
      case 'leader':
        this.announceHolds();
        return;
      case 'written':
        if (this.leading) void this.pull();
        return;
    }
  }

  /** Tells the other tabs what this tab's views hold open. */
  private announceHolds(): void {
    if (this.closed) return;
    const teamIds = new Set<string>();
    const issueIds = new Set<string>();
    for (const holds of this.localHolds.values()) {
      for (const id of holds.team_ids) teamIds.add(id);
      for (const id of holds.issue_ids) issueIds.add(id);
    }
    this.changes?.post({
      type: 'holds',
      tab_id: this.tabId,
      holds: { team_ids: [...teamIds], issue_ids: [...issueIds] },
    });
  }
}
