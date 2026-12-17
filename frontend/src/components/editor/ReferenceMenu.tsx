/**
 * The list the `#` reference picker opens under the caret: issues with their
 * status glyph and key, projects with their own mark, documents with the
 * project or initiative they belong to, and linked pull requests with their
 * state glyph and `repo#number`. The `[[` picker draws it over
 * documents only, with a last row that creates one. It only draws; the
 * editor owns the query, the highlight and what a pick writes.
 */

import type React from 'react';
import { LuFileText, LuPlus } from 'react-icons/lu';
import { cn } from '@webbpulse/ui';
import { pullRequestStateStyle } from '../../lib/pullRequestState';
import { referenceLabel, type ReferenceItem } from '../../lib/references';
import type { StatusLike } from '../../lib/statusAppearance';
import type { ProjectIconName } from '../../types/Api';
import { ProjectMark } from '../ui/ReferenceChip';
import { StatusIcon } from '../ui/StatusIcon';

/** Props for ReferenceMenu. */
export interface ReferenceMenuProps {
  items: ReferenceItem[];
  highlight: number;
  /** True while a search for the typed query is in flight. */
  loading: boolean;
  /** False while the query is too short to search, which shows a hint. */
  searchable: boolean;
  top: number;
  left: number;
  onChoose: (item: ReferenceItem) => void;
  onHighlight: (index: number) => void;
  /** Names the listbox. Defaults to the `#` picker's name. */
  ariaLabel?: string;
  /** Replaces the hint shown when there is nothing to pick. */
  hint?: string;
  /** The title a last row creates a document under, or none for no such row. */
  createTitle?: string | null;
  /** Called when the create row is picked. */
  onCreate?: () => void;
}

/** The status an issue hit carries, in the shape the glyph resolves. */
const statusOf = (
  item: Extract<ReferenceItem, { kind: 'issue' }>
): StatusLike | undefined =>
  item.statusCategory === null
    ? undefined
    : {
        category: item.statusCategory,
        color: item.statusColor,
        icon: item.statusIcon,
      };

/** The leading glyph of one row. */
const ItemGlyph: React.FC<{ item: ReferenceItem }> = ({ item }) => {
  switch (item.kind) {
    case 'issue':
      return (
        <StatusIcon
          status={statusOf(item)}
          className="h-3.5 w-3.5 shrink-0"
          {...(item.statusName === null ? {} : { name: item.statusName })}
        />
      );
    case 'project':
      return (
        <ProjectMark
          icon={item.icon as ProjectIconName | null}
          color={item.color}
        />
      );
    case 'document':
      return (
        <LuFileText
          aria-hidden="true"
          className="h-3 w-3 shrink-0 text-text-muted"
        />
      );
    case 'pull_request': {
      const style = pullRequestStateStyle(item.state);
      const Icon = style.icon;
      return (
        <Icon
          role="img"
          aria-label={`${style.label} pull request`}
          className={cn('h-3.5 w-3.5 shrink-0', style.colorClass)}
        />
      );
    }
  }
};

/** The text a row carries after its glyph. */
const ItemText: React.FC<{ item: ReferenceItem }> = ({ item }) => {
  switch (item.kind) {
    case 'issue':
      return (
        <>
          <span className="w-14 shrink-0 truncate font-mono text-xs text-text-faint">
            {item.key}
          </span>
          <span className="min-w-0 flex-1 truncate text-text">
            {item.title}
          </span>
        </>
      );
    case 'project':
      return (
        <>
          <span className="min-w-0 flex-1 truncate text-text">
            {referenceLabel(item)}
          </span>
          <span className="shrink-0 text-xs text-text-faint">Project</span>
        </>
      );
    case 'document':
      return (
        <>
          <span className="min-w-0 flex-1 truncate text-text">
            {referenceLabel(item)}
          </span>
          <span className="max-w-24 shrink-0 truncate text-xs text-text-faint">
            {item.parentName}
          </span>
        </>
      );
    case 'pull_request':
      return (
        <>
          <span className="min-w-0 flex-1 truncate text-text">
            {referenceLabel(item)}
          </span>
          <span className="max-w-28 shrink-0 truncate font-mono text-xs text-text-faint">
            {`${item.repository.split('/').pop() ?? item.repository}#${String(item.number)}`}
          </span>
        </>
      );
  }
};

/** The hint a row shows when there is nothing to pick. */
const emptyHint = (searchable: boolean, loading: boolean): string => {
  if (!searchable)
    return 'Type to search issues, projects, documents and pull requests';
  return loading ? 'Searching' : 'No matches';
};

/** The picker's listbox, anchored at the caret. */
export const ReferenceMenu: React.FC<ReferenceMenuProps> = ({
  items,
  highlight,
  loading,
  searchable,
  top,
  left,
  onChoose,
  onHighlight,
  ariaLabel = 'Reference an issue, project, document or pull request',
  hint,
  createTitle = null,
  onCreate,
}) => (
  <ul
    role="listbox"
    aria-label={ariaLabel}
    aria-busy={loading}
    className="absolute z-20 w-80 overflow-hidden rounded-md border border-line bg-overlay py-1 shadow-overlay"
    style={{ top, left }}
  >
    {items.length === 0 && createTitle === null ? (
      <li className="px-2 py-1.5 text-sm text-text-faint">
        {hint ?? emptyHint(searchable, loading)}
      </li>
    ) : (
      items.map((item, index) => (
        <li
          key={`${item.kind}-${item.id}`}
          role="option"
          aria-selected={index === highlight}
          data-kind={item.kind}
          className={cn(
            'flex cursor-pointer items-center gap-2 px-2 py-1.5 text-sm hover:bg-raised hover:text-text active:bg-line',
            index === highlight ? 'bg-raised text-text' : 'text-text-muted'
          )}
          onMouseDown={(event) => {
            event.preventDefault();
            onChoose(item);
          }}
          onMouseEnter={() => {
            onHighlight(index);
          }}
        >
          <ItemGlyph item={item} />
          <ItemText item={item} />
        </li>
      ))
    )}
    {createTitle !== null && (
      <li
        role="option"
        aria-selected={items.length === highlight}
        data-kind="create-document"
        className={cn(
          'flex cursor-pointer items-center gap-2 px-2 py-1.5 text-sm hover:bg-raised hover:text-text active:bg-line',
          items.length === highlight ? 'bg-raised text-text' : 'text-text-muted'
        )}
        onMouseDown={(event) => {
          event.preventDefault();
          onCreate?.();
        }}
        onMouseEnter={() => {
          onHighlight(items.length);
        }}
      >
        <LuPlus aria-hidden="true" className="h-3 w-3 shrink-0" />
        <span className="shrink-0">Create document:</span>
        <span className="min-w-0 flex-1 truncate text-text">{createTitle}</span>
      </li>
    )}
  </ul>
);

export default ReferenceMenu;
