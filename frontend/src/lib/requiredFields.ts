/**
 * A team's required fields: the ones every issue outside triage must have.
 *
 * The server holds the rule and refuses with `REQUIRED_FIELDS_MISSING`, whose
 * message the pages show as sent; these helpers let them say so before the
 * request, in the same terms.
 * A required estimate counts only while the team has an estimate scale, the
 * same exception the server makes.
 */

import type { IssueRead, RequiredIssueField, TeamRead } from '../types/Api';

/** Every field a team can require, in the order the server reports them. */
export const REQUIRED_ISSUE_FIELDS: readonly RequiredIssueField[] = [
  'project',
  'labels',
  'estimate',
  'priority',
  'assignee',
  'cycle',
];

/** How each field reads in a sentence such as "needs a project". */
export const REQUIRED_FIELD_NOUNS: Record<RequiredIssueField, string> = {
  project: 'a project',
  labels: 'a label',
  estimate: 'an estimate',
  priority: 'a priority',
  assignee: 'an assignee',
  cycle: 'a cycle',
};

/** How each field reads as a settings checkbox. */
export const REQUIRED_FIELD_LABELS: Record<RequiredIssueField, string> = {
  project: 'Project',
  labels: 'At least one label',
  estimate: 'Estimate',
  priority: 'Priority',
  assignee: 'Assignee',
  cycle: 'Cycle',
};

/**
 * The fields a team enforces, dropping an estimate while its scale is off.
 *
 * @param team - The team row, or undefined while it loads.
 * @returns The enforced fields in canonical order.
 */
export const enforcedFields = (
  team: Pick<TeamRead, 'required_fields' | 'estimate_scale'> | undefined
): RequiredIssueField[] => {
  const chosen = new Set(team?.required_fields ?? []);
  return REQUIRED_ISSUE_FIELDS.filter(
    (field) =>
      chosen.has(field) &&
      !(field === 'estimate' && team?.estimate_scale === 'off')
  );
};

/**
 * Whether one issue lacks one field.
 *
 * @param issue - The issue as read.
 * @param field - The field to check.
 * @returns True when the field is unset.
 */
const isMissing = (
  issue: Pick<
    IssueRead,
    | 'project_id'
    | 'label_ids'
    | 'estimate'
    | 'priority'
    | 'assignee_id'
    | 'cycle_id'
  >,
  field: RequiredIssueField
): boolean => {
  switch (field) {
    case 'project':
      return issue.project_id === null;
    case 'labels':
      return issue.label_ids.length === 0;
    case 'estimate':
      return issue.estimate === null;
    case 'priority':
      return issue.priority === 'none';
    case 'assignee':
      return issue.assignee_id === null;
    case 'cycle':
      return issue.cycle_id === null;
  }
};

/**
 * The enforced fields one issue still lacks.
 *
 * @param team - The issue's team, or undefined while it loads.
 * @param issue - The issue as read.
 * @returns The missing fields in canonical order.
 */
export const missingRequiredFields = (
  team: Pick<TeamRead, 'required_fields' | 'estimate_scale'> | undefined,
  issue: Parameters<typeof isMissing>[0]
): RequiredIssueField[] =>
  enforcedFields(team).filter((field) => isMissing(issue, field));

/**
 * The fields joined as a person reads them: "a project, a label and a priority".
 *
 * @param fields - The fields to name.
 * @returns The phrase, empty for no fields.
 */
export const describeFields = (
  fields: readonly RequiredIssueField[]
): string => {
  const nouns = fields.map((field) => REQUIRED_FIELD_NOUNS[field]);
  if (nouns.length <= 1) return nouns.join('');
  return `${nouns.slice(0, -1).join(', ')} and ${nouns[nouns.length - 1] ?? ''}`;
};

/**
 * The stored list with one field turned on or off, in canonical order.
 *
 * @param stored - The team's current required fields.
 * @param field - The field the checkbox names.
 * @param on - Whether it is now required.
 * @returns The list to save.
 */
export const toggleRequired = (
  stored: readonly RequiredIssueField[],
  field: RequiredIssueField,
  on: boolean
): RequiredIssueField[] =>
  REQUIRED_ISSUE_FIELDS.filter((option) =>
    option === field ? on : stored.includes(option)
  );
