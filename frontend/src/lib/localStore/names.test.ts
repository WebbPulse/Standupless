/**
 * The store's names: each database carries the person, the workspace and the
 * schema version, and reads back into those parts.
 */

import { describe, expect, it } from 'vitest';
import {
  LOCAL_STORE_SCHEMA_VERSION,
  changeChannelName,
  leaderLockName,
  localStoreName,
  parseLocalStoreName,
} from './names';

describe('local store names', () => {
  it('names the database by person, workspace and schema version', () => {
    expect(localStoreName('u1', 'w1')).toBe(
      `standupless-store:u1:w1:v${String(LOCAL_STORE_SCHEMA_VERSION)}`
    );
    expect(localStoreName('u1', 'w1', 7)).toBe('standupless-store:u1:w1:v7');
  });

  it('reads a store name back into its parts', () => {
    expect(parseLocalStoreName('standupless-store:u1:w1:v3')).toEqual({
      userId: 'u1',
      workspaceId: 'w1',
      version: 3,
    });
  });

  it('refuses a name the store did not write', () => {
    expect(parseLocalStoreName('standupless:u1:w1')).toBeNull();
    expect(parseLocalStoreName('standupless-store:u1:w1')).toBeNull();
    expect(parseLocalStoreName('standupless-store:u1:w1:vX')).toBeNull();
  });

  it('keeps the lock and the change channel apart per person and workspace', () => {
    expect(leaderLockName('u1', 'w1')).toBe('standupless-store:u1:w1');
    expect(changeChannelName('u1', 'w1')).toBe(
      'standupless-store:u1:w1:changes'
    );
    expect(leaderLockName('u2', 'w1')).not.toBe(leaderLockName('u1', 'w1'));
  });
});
