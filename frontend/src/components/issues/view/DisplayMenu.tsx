/**
 * The display options of a list or board: the layout, the grouping and
 * sub-grouping, the ordering and its direction, whether empty groups,
 * sub-issues and completed issues show, what group headers read, and which
 * properties the rows carry. A project's list also offers its triage issues.
 * Every change lands in the URL at once, so the menu is a live control rather
 * than a form with a save button. On a team's own issues an admin may also
 * keep the current display as the team default every member opens with.
 */

import type React from 'react';
import {
  LuArrowDown,
  LuArrowUp,
  LuKanban,
  LuList,
  LuSlidersHorizontal,
} from 'react-icons/lu';
import type { IssueListSort } from '../../../api/issues';
import type { ViewGroupHeader } from '../../../api/views';
import { cn } from '../../../lib/cn';
import { FOCUS_FIELD } from '../../../lib/focusGrouping';
import {
  COMPLETED_WINDOWS,
  COMPLETED_WINDOW_LABELS,
  CUSTOMER_PROPERTIES,
  DISPLAY_PROPERTIES,
  GROUP_FIELDS,
  GROUP_HEADERS,
  GROUP_HEADER_LABELS,
  fieldsFor,
  groupFieldLabel,
  ORDERINGS,
  ORDERING_LABELS,
  PROPERTY_LABELS,
  type CompletedWindow,
  type GroupField,
  type IssueContext,
  type ViewState,
  withLayout,
} from '../../../lib/issueView';
import Button from '../../ui/button';
import { Popover } from '../../ui/popover';
import { Select } from '../../ui/select';

/** Props for DisplayMenu. */
export interface DisplayMenuProps {
  state: ViewState;
  onChange: (state: ViewState) => void;
  /** Puts every display option back to the page's own, or undefined when they match. */
  onReset?: (() => void) | undefined;
  /**
   * The fields this list groups by. Only a project's own list offers its
   * milestones, so the default leaves the milestone grouping out.
   */
  groupFields?: GroupField[];
  /** The labels the list knows, so a label group grouping reads by its group's name. */
  context?: Pick<IssueContext, 'labels'>;
  /** True in an archive, whose rows are all archived, so the archived toggle is left out. */
  archive?: boolean;
  /**
   * The team default actions an admin sees, or undefined where the list has
   * no team default or the caller cannot change it.
   */
  teamDefault?: TeamDefaultActions | undefined;
  /**
   * True where the list is sorted on the server and the reader may see
   * customers, so the customer request and revenue orderings and the
   * customers and customer revenue properties are offered.
   */
  customerSorts?: boolean;
  /**
   * True where a team the list covers estimates, so group headers may read
   * the total estimate instead of the issue count.
   */
  estimates?: boolean;
  /**
   * The triage switch of a list that hides triage issues by default, such as
   * a project's, or undefined where the list offers none.
   */
  triage?: TriageToggle | undefined;
}

/** Whether a list shows issues still waiting in their team's triage. */
export interface TriageToggle {
  shown: boolean;
  onChange: (shown: boolean) => void;
}

/** The orderings that read the customers who asked for each issue. */
const CUSTOMER_ORDERINGS: ReadonlySet<IssueListSort> = new Set([
  'customer_requests_desc',
  'customer_important_desc',
  'customer_revenue_desc',
]);

/** What an admin can do with a team's default display from the menu. */
export interface TeamDefaultActions {
  /** Keeps the current display as what every member of the team opens with. */
  onSave?: (() => void) | undefined;
  /** Drops the team default, so members open with the built-in display. */
  onClear?: (() => void) | undefined;
  /** True while a save or clear is in flight. */
  busy?: boolean;
}

/** One labelled row of the menu. */
const Row: React.FC<{
  label: string;
  htmlFor?: string;
  children: React.ReactNode;
}> = ({ label, htmlFor, children }) => (
  <div className="flex items-center justify-between gap-4">
    <label htmlFor={htmlFor} className="text-xs text-text-muted">
      {label}
    </label>
    {children}
  </div>
);

const SELECT_CLASS = 'h-7 w-40 py-0 text-xs';

/** The look of a text action in the menu's footer. */
const FOOTER_ACTION =
  'text-xs text-text-muted hover:text-text focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:opacity-50';

/** One on or off view option, drawn as a labelled switch. */
const Toggle: React.FC<{
  id: string;
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}> = ({ id, label, checked, onChange }) => (
  <Row label={label} htmlFor={id}>
    <input
      id={id}
      type="checkbox"
      role="switch"
      checked={checked}
      onChange={(event) => {
        onChange(event.target.checked);
      }}
      className="h-4 w-7 cursor-pointer accent-accent"
    />
  </Row>
);

const NO_LABELS: Pick<IssueContext, 'labels'> = { labels: [] };

/**
 * The groupings offered with the current ones kept, so a saved label group
 * grouping still shows while the labels load or after its group is gone.
 */
const withCurrent = (
  fields: GroupField[],
  current: GroupField[]
): GroupField[] => {
  const missing = current.filter(
    (field, index) =>
      !fields.includes(field) && current.indexOf(field) === index
  );
  if (missing.length === 0) return fields;
  const at = fields.indexOf('none');
  return at === -1
    ? [...fields, ...missing]
    : [...fields.slice(0, at), ...missing, ...fields.slice(at)];
};

/** The Display button and its panel. */
export const DisplayMenu: React.FC<DisplayMenuProps> = ({
  state,
  onChange,
  onReset,
  groupFields: offered = fieldsFor(GROUP_FIELDS, {}),
  context = NO_LABELS,
  archive = false,
  teamDefault,
  customerSorts = false,
  estimates = false,
  triage,
}) => {
  const teamSave = teamDefault?.onSave;
  const teamClear = teamDefault?.onClear;
  const busy = teamDefault?.busy === true;
  const set = (patch: Partial<ViewState>): void => {
    onChange({ ...state, ...patch });
  };
  const groupFields = withCurrent(offered, [state.groupBy, state.subGroupBy]);
  const shownProperties = DISPLAY_PROPERTIES.filter(
    (property) =>
      customerSorts ||
      !CUSTOMER_PROPERTIES.includes(property) ||
      state.visible.includes(property)
  );
  const layouts = [
    { value: 'list', label: 'List', icon: <LuList className="h-4 w-4" /> },
    { value: 'board', label: 'Board', icon: <LuKanban className="h-4 w-4" /> },
  ] as const;

  return (
    <Popover
      label="Display options"
      align="end"
      contentClassName="w-80 p-0"
      trigger={(props) => (
        <Button {...props} size="sm" variant="secondary" className="gap-1.5">
          <LuSlidersHorizontal aria-hidden="true" className="h-3.5 w-3.5" />
          Display
        </Button>
      )}
    >
      <div className="flex flex-col gap-3 p-3">
        <div
          role="radiogroup"
          aria-label="Layout"
          className="grid grid-cols-2 gap-1.5"
        >
          {layouts.map((layout) => {
            const active = state.layout === layout.value;
            return (
              <button
                key={layout.value}
                type="button"
                role="radio"
                aria-checked={active}
                onClick={() => {
                  set(withLayout(state, layout.value));
                }}
                className={cn(
                  'flex h-14 flex-col items-center justify-center gap-1 rounded-md border text-xs focus-visible:outline-2 focus-visible:outline-accent',
                  active
                    ? 'border-line-strong bg-raised text-text'
                    : 'border-line text-text-muted hover:border-line-strong hover:text-text'
                )}
              >
                {layout.icon}
                {layout.label}
              </button>
            );
          })}
        </div>
        <Row
          label={state.layout === 'board' ? 'Columns' : 'Grouping'}
          htmlFor="display-group"
        >
          <Select
            id="display-group"
            className={SELECT_CLASS}
            value={state.groupBy}
            onChange={(event) => {
              const groupBy = event.target.value as GroupField;
              set({
                groupBy,
                subGroupBy:
                  state.subGroupBy === groupBy ? 'none' : state.subGroupBy,
              });
            }}
          >
            {groupFields
              .filter((field) => state.layout === 'list' || field !== 'none')
              .map((field) => (
                <option key={field} value={field}>
                  {groupFieldLabel(field, context)}
                </option>
              ))}
          </Select>
        </Row>
        <Row
          label={state.layout === 'board' ? 'Rows' : 'Sub-grouping'}
          htmlFor="display-sub"
        >
          <Select
            id="display-sub"
            className={SELECT_CLASS}
            value={state.subGroupBy}
            disabled={state.groupBy === 'none'}
            onChange={(event) => {
              set({ subGroupBy: event.target.value as GroupField });
            }}
          >
            {groupFields
              .filter(
                (field) =>
                  field === 'none' ||
                  (field !== state.groupBy && field !== FOCUS_FIELD)
              )
              .map((field) => (
                <option key={field} value={field}>
                  {groupFieldLabel(field, context)}
                </option>
              ))}
          </Select>
        </Row>
        <Row label="Ordering" htmlFor="display-order">
          <div className="flex items-center gap-1">
            <button
              type="button"
              aria-label="Reverse ordering"
              aria-pressed={state.reverse}
              title={
                state.ordering === 'manual'
                  ? 'Manual ordering has one direction'
                  : 'Reverse ordering'
              }
              disabled={state.ordering === 'manual'}
              onClick={() => {
                set({ reverse: !state.reverse });
              }}
              className={cn(
                'flex h-7 w-7 items-center justify-center rounded-md border text-text-muted focus-visible:outline-2 focus-visible:outline-accent disabled:cursor-not-allowed disabled:opacity-50',
                state.reverse
                  ? 'border-line-strong bg-raised text-text'
                  : 'border-line hover:border-line-strong hover:text-text'
              )}
            >
              {state.reverse ? (
                <LuArrowUp aria-hidden="true" className="h-3.5 w-3.5" />
              ) : (
                <LuArrowDown aria-hidden="true" className="h-3.5 w-3.5" />
              )}
            </button>
            <Select
              id="display-order"
              className="h-7 w-32 py-0 text-xs"
              value={state.ordering}
              onChange={(event) => {
                const ordering = event.target.value as IssueListSort;
                set({
                  ordering,
                  reverse: ordering === 'manual' ? false : state.reverse,
                });
              }}
            >
              {ORDERINGS.filter(
                (ordering) =>
                  customerSorts ||
                  !CUSTOMER_ORDERINGS.has(ordering) ||
                  ordering === state.ordering
              ).map((ordering) => (
                <option key={ordering} value={ordering}>
                  {ORDERING_LABELS[ordering]}
                </option>
              ))}
            </Select>
          </div>
        </Row>
        <Toggle
          id="display-recency"
          label="Order completed by recency"
          checked={state.completedByRecency}
          onChange={(completedByRecency) => {
            set({ completedByRecency });
          }}
        />
      </div>
      <div className="flex flex-col gap-2.5 border-t border-line p-3">
        <p className="text-xs text-text-muted">View options</p>
        <Toggle
          id="display-subs"
          label="Show sub-issues"
          checked={state.showSubIssues}
          onChange={(showSubIssues) => {
            set({ showSubIssues });
          }}
        />
        <Row label="Completed issues" htmlFor="display-done">
          <Select
            id="display-done"
            className={SELECT_CLASS}
            value={state.completed}
            onChange={(event) => {
              set({ completed: event.target.value as CompletedWindow });
            }}
          >
            {COMPLETED_WINDOWS.map((window) => (
              <option key={window} value={window}>
                {COMPLETED_WINDOW_LABELS[window]}
              </option>
            ))}
          </Select>
        </Row>
        {!archive && (
          <Toggle
            id="display-archived"
            label="Show archived issues"
            checked={state.showArchived}
            onChange={(showArchived) => {
              set({ showArchived });
            }}
          />
        )}
        {triage !== undefined && (
          <Toggle
            id="display-triage"
            label="Show triage issues"
            checked={triage.shown}
            onChange={triage.onChange}
          />
        )}
        <Toggle
          id="display-empty"
          label="Show empty groups"
          checked={state.showEmpty}
          onChange={(showEmpty) => {
            set({ showEmpty });
          }}
        />
        {(estimates || state.groupHeader !== 'count') && (
          <Row label="Group header" htmlFor="display-head">
            <Select
              id="display-head"
              className={SELECT_CLASS}
              value={state.groupHeader}
              onChange={(event) => {
                set({ groupHeader: event.target.value as ViewGroupHeader });
              }}
            >
              {GROUP_HEADERS.map((header) => (
                <option key={header} value={header}>
                  {GROUP_HEADER_LABELS[header]}
                </option>
              ))}
            </Select>
          </Row>
        )}
      </div>
      <div className="border-t border-line p-3">
        <p className="mb-2 text-xs text-text-muted">Display properties</p>
        <div className="flex flex-wrap gap-1.5">
          {shownProperties.map((property) => {
            const on = state.visible.includes(property);
            return (
              <button
                key={property}
                type="button"
                aria-pressed={on}
                onClick={() => {
                  set({
                    visible: on
                      ? state.visible.filter((item) => item !== property)
                      : DISPLAY_PROPERTIES.filter(
                          (item) =>
                            item === property || state.visible.includes(item)
                        ),
                  });
                }}
                className={cn(
                  'h-6 rounded-full border px-2 text-2xs focus-visible:outline-2 focus-visible:outline-accent',
                  on
                    ? 'border-line-strong bg-raised text-text'
                    : 'border-line text-text-faint hover:text-text-muted'
                )}
              >
                {PROPERTY_LABELS[property]}
              </button>
            );
          })}
        </div>
      </div>
      {(onReset !== undefined ||
        teamSave !== undefined ||
        teamClear !== undefined) && (
        <div className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1 border-t border-line px-3 py-2">
          {teamClear !== undefined && (
            <button
              type="button"
              disabled={busy}
              onClick={teamClear}
              className={FOOTER_ACTION}
            >
              Clear team default
            </button>
          )}
          {teamSave !== undefined && (
            <button
              type="button"
              disabled={busy}
              onClick={teamSave}
              className={FOOTER_ACTION}
            >
              Save as team default
            </button>
          )}
          {onReset !== undefined && (
            <button type="button" onClick={onReset} className={FOOTER_ACTION}>
              Reset to default
            </button>
          )}
        </div>
      )}
    </Popover>
  );
};

export default DisplayMenu;
