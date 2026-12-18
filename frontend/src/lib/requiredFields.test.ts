/**
 * Pins the client's reading of a team's required fields to the server's: the
 * canonical order, the estimate exemption while the scale is off, and the
 * sentence the accept form shows.
 */

import { describe, expect, it } from 'vitest';
import {
  describeFields,
  enforcedFields,
  missingRequiredFields,
  toggleRequired,
} from './requiredFields';

const BARE = {
  project_id: null,
  label_ids: [],
  estimate: null,
  priority: 'none' as const,
  assignee_id: null,
  cycle_id: null,
};

describe('requiredFields', () => {
  it('enforces nothing for a team without the rule', () => {
    expect(enforcedFields({ estimate_scale: 'tshirt' })).toEqual([]);
    expect(enforcedFields(undefined)).toEqual([]);
  });

  it('keeps the canonical order and skips an estimate while the scale is off', () => {
    expect(
      enforcedFields({
        required_fields: ['priority', 'estimate', 'project'],
        estimate_scale: 'off',
      })
    ).toEqual(['project', 'priority']);
  });

  it('names only the fields the issue lacks', () => {
    const team = {
      required_fields: ['project', 'labels', 'estimate', 'priority'] as const,
      estimate_scale: 'tshirt' as const,
    };
    expect(
      missingRequiredFields(
        { ...team, required_fields: [...team.required_fields] },
        { ...BARE, label_ids: ['bug'], priority: 'high' }
      )
    ).toEqual(['project', 'estimate']);
  });

  it('joins the fields as a sentence reads them', () => {
    expect(describeFields([])).toBe('');
    expect(describeFields(['cycle'])).toBe('a cycle');
    expect(describeFields(['project', 'labels', 'assignee'])).toBe(
      'a project, a label and an assignee'
    );
  });

  it('turns one field on or off and keeps the canonical order', () => {
    expect(toggleRequired(['priority'], 'project', true)).toEqual([
      'project',
      'priority',
    ]);
    expect(toggleRequired(['project', 'priority'], 'project', false)).toEqual([
      'priority',
    ]);
  });
});
