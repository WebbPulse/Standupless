/**
 * The sign out wipe: every store database of every person is deleted, other
 * databases are left alone, every tab is told, and the local index finds
 * databases where the browser cannot list them.
 */

import { IDBFactory } from 'fake-indexeddb';
import { beforeEach, describe, expect, it } from 'vitest';
import { ChannelHub } from '../../test/localStore';
import { openLocalDatabase } from './database';
import { LOCAL_STORE_WIPE_CHANNEL, localStoreName } from './names';
import {
  LOCAL_STORE_REGISTRY_KEY,
  discardOtherUsers,
  discardStaleVersions,
  listLocalStores,
  registerLocalStore,
  wipeLocalStores,
} from './wipe';

let factory: IDBFactory;
let hub: ChannelHub;

/**
 * Creates a database by name.
 *
 * @param name - The database name.
 */
const create = async (name: string): Promise<void> => {
  const db = await openLocalDatabase(factory, name);
  db.close();
};

/**
 * The databases the factory holds.
 *
 * @returns Their names, sorted.
 */
const names = async (): Promise<string[]> =>
  (await factory.databases())
    .flatMap((info) => (info.name === undefined ? [] : [info.name]))
    .sort();

beforeEach(() => {
  factory = new IDBFactory();
  hub = new ChannelHub();
});

describe('wipeLocalStores', () => {
  it('deletes every store database and leaves other databases alone', async () => {
    await create(localStoreName('u1', 'w1'));
    await create(localStoreName('u1', 'w2'));
    await create(localStoreName('u2', 'w1'));
    await create('standupless:u1:w1');

    const deleted = await wipeLocalStores({ factory, openChannel: hub.open });

    expect(deleted.sort()).toEqual(
      [
        localStoreName('u1', 'w1'),
        localStoreName('u1', 'w2'),
        localStoreName('u2', 'w1'),
      ].sort()
    );
    expect(await names()).toEqual(['standupless:u1:w1']);
  });

  it('tells every tab before it deletes', async () => {
    await wipeLocalStores({ factory, openChannel: hub.open });

    expect(hub.posted).toEqual([
      { name: LOCAL_STORE_WIPE_CHANNEL, message: { type: 'wipe' } },
    ]);
  });

  it('finds databases through the local index where the browser cannot list them', async () => {
    const name = localStoreName('u1', 'w1');
    await create(name);
    registerLocalStore(name);
    const unlisted = Object.assign(factory, { databases: undefined });

    expect(await listLocalStores(unlisted)).toEqual([name]);
    expect(
      await wipeLocalStores({ factory: unlisted, openChannel: hub.open })
    ).toEqual([name]);
    expect(localStorage.getItem(LOCAL_STORE_REGISTRY_KEY)).toBeNull();
  });

  it('clears the index and never throws without IndexedDB', async () => {
    registerLocalStore(localStoreName('u1', 'w1'));

    await expect(
      wipeLocalStores({ factory: null, openChannel: hub.open })
    ).resolves.toEqual([]);
    expect(localStorage.getItem(LOCAL_STORE_REGISTRY_KEY)).toBeNull();
  });
});

describe('discardStaleVersions', () => {
  it('deletes only the same person and workspace under another version', async () => {
    await create(localStoreName('u1', 'w1', 1));
    await create(localStoreName('u1', 'w1', 2));
    await create(localStoreName('u1', 'w2', 1));
    await create(localStoreName('u2', 'w1', 1));

    const deleted = await discardStaleVersions(factory, 'u1', 'w1', 2);

    expect(deleted).toEqual([localStoreName('u1', 'w1', 1)]);
    expect(await names()).toEqual(
      [
        localStoreName('u1', 'w1', 2),
        localStoreName('u1', 'w2', 1),
        localStoreName('u2', 'w1', 1),
      ].sort()
    );
  });
});

describe('discardOtherUsers', () => {
  it('deletes only other people’s store databases', async () => {
    await create(localStoreName('u1', 'w1'));
    await create(localStoreName('u1', 'w2'));
    await create(localStoreName('u2', 'w1'));
    await create('standupless:u2:w1');

    const deleted = await discardOtherUsers(factory, 'u1');

    expect(deleted).toEqual([localStoreName('u2', 'w1')]);
    expect(await names()).toEqual(
      [
        'standupless:u2:w1',
        localStoreName('u1', 'w1'),
        localStoreName('u1', 'w2'),
      ].sort()
    );
  });

  it('finds other people’s databases through the local index where the browser cannot list them', async () => {
    const mine = localStoreName('u1', 'w1');
    const theirs = localStoreName('u2', 'w1');
    await create(mine);
    await create(theirs);
    registerLocalStore(mine);
    registerLocalStore(theirs);
    const unlisted = Object.assign(factory, { databases: undefined });

    expect(await discardOtherUsers(unlisted, 'u1')).toEqual([theirs]);
    expect(localStorage.getItem(LOCAL_STORE_REGISTRY_KEY)).toBe(
      JSON.stringify([mine])
    );
  });

  it('keeps a database the browser refuses to delete in the index for the next start', async () => {
    const theirs = localStoreName('u2', 'w1');
    registerLocalStore(theirs);
    const refusing = Object.assign(factory, {
      databases: undefined,
      deleteDatabase: (): IDBOpenDBRequest => {
        const request = {
          error: new DOMException('refused'),
          onsuccess: null,
          onerror: null,
        } as unknown as IDBOpenDBRequest;
        queueMicrotask(() => {
          request.onerror?.call(request, new Event('error'));
        });
        return request;
      },
    });

    expect(await discardOtherUsers(refusing, 'u1')).toEqual([]);
    expect(localStorage.getItem(LOCAL_STORE_REGISTRY_KEY)).toBe(
      JSON.stringify([theirs])
    );
  });
});
