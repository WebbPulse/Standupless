import { describe, expect, it } from 'vitest';
import type { MemberRead } from '../types/Api';
import {
  actorLabel,
  agentsOf,
  isAgent,
  isAgentActor,
  withAgents,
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

const member = (fields: Partial<MemberRead>): MemberRead => ({
  user_id: 'u',
  email: 'u@example.com',
  display_name: 'u',
  role: 'member',
  joined_at: '2026-12-01T00:00:00Z',
  ...fields,
});

const omni = member({
  user_id: 'agent-omni',
  email: 'agent-omni@agents.invalid',
  display_name: 'omnissiah',
  role: 'app',
});

describe('agentsOf', () => {
  it('keeps only the active agents and marks them as apps', () => {
    const asleep = member({
      user_id: 'agent-off',
      role: 'app',
      status: 'suspended',
    });
    const found = agentsOf([member({ user_id: 'ada' }), omni, asleep]);
    expect(found.map((agent) => agent.user_id)).toEqual(['agent-omni']);
    expect(found.every(isAgent)).toBe(true);
  });
});

describe('withAgents', () => {
  it('appends the agents a team list lacks, once each', () => {
    const agents = agentsOf([omni]);
    const merged = withAgents(people, agents);
    expect(merged.map((person) => person.user_id)).toEqual([
      'user-ada',
      'agent-omni',
    ]);
    expect(withAgents(merged, agents)).toHaveLength(2);
    expect(isAgent(people[0] as Assignable)).toBe(false);
  });
});

describe('actorLabel for an agent', () => {
  it('names an agent actor by its handle when the page knows it', () => {
    expect(
      actorLabel('app', 'agent-omni', withAgents(people, agentsOf([omni])))
    ).toBe('omnissiah');
  });
});

describe('isAgentActor', () => {
  const known = withAgents(people, agentsOf([omni]));

  it('marks an app actor the page knows as an agent', () => {
    expect(isAgentActor('app', 'agent-omni', known)).toBe(true);
  });

  it('leaves a workspace key, a person, an integration and the product unmarked', () => {
    expect(isAgentActor('app', 'svc#ws-1', known)).toBe(false);
    expect(isAgentActor('user', 'user-ada', known)).toBe(false);
    expect(isAgentActor('github', 'github:octocat', known)).toBe(false);
    expect(isAgentActor('system', 'system', known)).toBe(false);
  });
});
