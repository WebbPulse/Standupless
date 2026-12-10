import { describe, expect, it } from 'vitest';
import {
  actorLabel,
  WORKSPACE_KEY_ACTOR,
  type Assignable,
} from './issuePeople';

const people: Assignable[] = [
  {
    user_id: 'user-ada',
    email: 'ada@example.com',
    display_name: 'Ada',
    avatar_url: null,
  },
];

describe('actorLabel', () => {
  it('names a workspace API key change as the key, not an unknown person', () => {
    expect(actorLabel('app', 'svc#ws-1', people)).toBe(WORKSPACE_KEY_ACTOR);
  });

  it('names a person, an integration and the product as before', () => {
    expect(actorLabel('user', 'user-ada', people)).toBe('Ada');
    expect(actorLabel('user', 'user-gone', people)).toBe('Unknown');
    expect(actorLabel('github', 'github:octocat', people)).toBe('GitHub');
    expect(actorLabel('system', 'system', people)).toBe('Standupless');
  });
});
