/**
 * The IndexedDB layer under the local store. It persists what the in-memory
 * mirror holds and is read once, when a tab opens the store or takes over as
 * leader; reads never query it. Four object stores: `issues` without bodies,
 * indexed on the fields lists filter by; `bodies`, a cache of descriptions by
 * issue and body version; `reference`, the teams, statuses, labels and the
 * rest; and `meta`, the cursors, completeness and bootstrap record.
 *
 * Every record read back is parsed against its schema and dropped when it
 * does not match, so a corrupt or foreign row never reaches the mirror.
 */

import { z } from 'zod';
import {
  SyncIssueReadSchema,
  SyncReferenceReadSchema,
} from '../../api/schemas.generated';
import type { SyncReference } from '../../api/sync';
import {
  BodyEntrySchema,
  StoreMetaSchema,
  TeamMetaSchema,
  type BodyEntry,
  type StoreMeta,
  type SyncIssue,
  type TeamMeta,
} from './types';

/** The object store issues are kept in. */
export const ISSUES_STORE = 'issues';
/** The object store issue descriptions are cached in. */
export const BODIES_STORE = 'bodies';
/** The object store the reference body is kept in. */
export const REFERENCE_STORE = 'reference';
/** The object store cursors and the bootstrap record are kept in. */
export const META_STORE = 'meta';

/** The issue fields indexed for list filters. */
export const ISSUE_INDEXES = [
  'team_id',
  'status_id',
  'assignee_id',
  'project_id',
  'cycle_id',
] as const;

const REFERENCE_KEY = 'reference';
const STORE_META_KEY = 'store';
const TEAM_META_PREFIX = 'team:';

const ReferenceRecordSchema = z.object({
  id: z.literal(REFERENCE_KEY),
  value: SyncReferenceReadSchema,
});

const BodyKeySchema = z.object({ key: z.string() });

const MetaRecordSchema = z.object({ key: z.string(), value: z.unknown() });

/** Everything a store database holds, as read when a tab opens it. */
export interface StoreSnapshot {
  issues: SyncIssue[];
  bodies: BodyEntry[];
  /** Keys of stored descriptions that do not parse, such as ones written before they named a team. */
  unreadableBodyKeys: string[];
  reference: SyncReference | null;
  teams: TeamMeta[];
  meta: StoreMeta | null;
}

/** One write to a store database, applied in a single transaction. */
export interface StoreWrite {
  putIssues?: readonly SyncIssue[];
  deleteIssueIds?: readonly string[];
  reference?: SyncReference;
  putTeams?: readonly TeamMeta[];
  deleteTeamIds?: readonly string[];
  meta?: StoreMeta;
  putBodies?: readonly BodyEntry[];
  deleteBodyKeys?: readonly string[];
}

/**
 * Waits for one request to finish.
 *
 * @param request - The request.
 * @returns Its result.
 * @throws DOMException when the request fails.
 */
const requestResult = <T>(request: IDBRequest<T>): Promise<T> =>
  new Promise((resolve, reject) => {
    request.onsuccess = () => {
      resolve(request.result);
    };
    request.onerror = () => {
      reject(request.error ?? new Error('IndexedDB request failed'));
    };
  });

/**
 * Waits for a transaction to commit.
 *
 * @param transaction - The transaction.
 * @returns Resolves once it commits.
 * @throws DOMException when it fails or aborts.
 */
const transactionDone = (transaction: IDBTransaction): Promise<void> =>
  new Promise((resolve, reject) => {
    transaction.oncomplete = () => {
      resolve();
    };
    transaction.onerror = () => {
      reject(transaction.error ?? new Error('IndexedDB transaction failed'));
    };
    transaction.onabort = () => {
      reject(transaction.error ?? new Error('IndexedDB transaction aborted'));
    };
  });

/**
 * Creates the object stores and indexes of a new store database.
 *
 * @param db - The database being created.
 */
const createSchema = (db: IDBDatabase): void => {
  const issues = db.createObjectStore(ISSUES_STORE, { keyPath: 'id' });
  for (const field of ISSUE_INDEXES) issues.createIndex(field, field);
  issues.createIndex('label_ids', 'label_ids', { multiEntry: true });
  const bodies = db.createObjectStore(BODIES_STORE, { keyPath: 'key' });
  bodies.createIndex('last_read_at', 'last_read_at');
  db.createObjectStore(REFERENCE_STORE, { keyPath: 'id' });
  db.createObjectStore(META_STORE, { keyPath: 'key' });
};

/**
 * Parses each row and keeps the ones that match.
 *
 * @param schema - The schema a row must match.
 * @param rows - The rows read.
 * @returns The rows that matched, parsed.
 */
const parseRows = <T>(schema: z.ZodType<T>, rows: readonly unknown[]): T[] => {
  const kept: T[] = [];
  for (const row of rows) {
    const parsed = schema.safeParse(row);
    if (parsed.success) kept.push(parsed.data);
  }
  return kept;
};

/** One open store database. */
export class LocalDatabase {
  /**
   * Wraps an open connection.
   *
   * @param db - The connection.
   */
  constructor(private readonly db: IDBDatabase) {}

  /**
   * Reads everything the database holds.
   *
   * @returns The snapshot, with every unreadable record left out.
   * @throws DOMException when the read fails.
   */
  async read(): Promise<StoreSnapshot> {
    const transaction = this.db.transaction(
      [ISSUES_STORE, BODIES_STORE, REFERENCE_STORE, META_STORE],
      'readonly'
    );
    const [issueRows, bodyRows, referenceRows, metaRows] = await Promise.all([
      requestResult<unknown[]>(transaction.objectStore(ISSUES_STORE).getAll()),
      requestResult<unknown[]>(transaction.objectStore(BODIES_STORE).getAll()),
      requestResult<unknown[]>(
        transaction.objectStore(REFERENCE_STORE).getAll()
      ),
      requestResult<unknown[]>(transaction.objectStore(META_STORE).getAll()),
    ]);
    const metaRecords = parseRows(MetaRecordSchema, metaRows);
    const teams = parseRows(
      TeamMetaSchema,
      metaRecords
        .filter((record) => record.key.startsWith(TEAM_META_PREFIX))
        .map((record) => record.value)
    );
    const storeRecord = metaRecords.find(
      (record) => record.key === STORE_META_KEY
    );
    const meta =
      storeRecord === undefined
        ? null
        : (StoreMetaSchema.safeParse(storeRecord.value).data ?? null);
    return {
      issues: parseRows(SyncIssueReadSchema, issueRows),
      bodies: parseRows(BodyEntrySchema, bodyRows),
      unreadableBodyKeys: parseRows(
        BodyKeySchema,
        bodyRows.filter((row) => !BodyEntrySchema.safeParse(row).success)
      ).map((row) => row.key),
      reference:
        parseRows(ReferenceRecordSchema, referenceRows)[0]?.value ?? null,
      teams,
      meta,
    };
  }

  /**
   * Applies one write in a single transaction.
   *
   * @param write - What to put and delete.
   * @returns Resolves once the transaction commits.
   * @throws DOMException when the write fails, for example on a full quota.
   */
  async write(write: StoreWrite): Promise<void> {
    const transaction = this.db.transaction(
      [ISSUES_STORE, BODIES_STORE, REFERENCE_STORE, META_STORE],
      'readwrite'
    );
    const done = transactionDone(transaction);
    const issues = transaction.objectStore(ISSUES_STORE);
    const bodies = transaction.objectStore(BODIES_STORE);
    const meta = transaction.objectStore(META_STORE);
    for (const id of write.deleteIssueIds ?? []) issues.delete(id);
    for (const issue of write.putIssues ?? []) issues.put(issue);
    for (const key of write.deleteBodyKeys ?? []) bodies.delete(key);
    for (const body of write.putBodies ?? []) bodies.put(body);
    if (write.reference !== undefined) {
      transaction
        .objectStore(REFERENCE_STORE)
        .put({ id: REFERENCE_KEY, value: write.reference });
    }
    for (const teamId of write.deleteTeamIds ?? []) {
      meta.delete(`${TEAM_META_PREFIX}${teamId}`);
    }
    for (const team of write.putTeams ?? []) {
      meta.put({ key: `${TEAM_META_PREFIX}${team.team_id}`, value: team });
    }
    if (write.meta !== undefined) {
      meta.put({ key: STORE_META_KEY, value: write.meta });
    }
    await done;
  }

  /** Closes the connection. */
  close(): void {
    this.db.close();
  }
}

/**
 * Opens a store database, creating it on first use. The connection closes
 * itself when another tab asks to delete or upgrade the database, so a sign
 * out wipe in one tab is never blocked by another.
 *
 * @param factory - The IndexedDB factory.
 * @param name - The database name.
 * @returns The open database.
 * @throws DOMException when the browser refuses to open it.
 */
export const openLocalDatabase = (
  factory: IDBFactory,
  name: string
): Promise<LocalDatabase> =>
  new Promise((resolve, reject) => {
    const request = factory.open(name, 1);
    request.onupgradeneeded = () => {
      createSchema(request.result);
    };
    request.onsuccess = () => {
      const db = request.result;
      db.onversionchange = () => {
        db.close();
      };
      resolve(new LocalDatabase(db));
    };
    request.onerror = () => {
      reject(request.error ?? new Error(`Could not open ${name}`));
    };
  });
