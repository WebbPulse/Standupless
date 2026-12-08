/**
 * The issues this one blocks, is blocked by, relates to or duplicates, grouped
 * by how they relate in a rail section. Each row links to the other issue and
 * shows its status, which the links route carries for every target in any team
 * the caller can see; adding one opens the relation
 * dialog, so the rail stays a list rather than a form. Each group heading
 * carries its relation glyph, and a blocking link whose blocker is finished
 * reads under Related, so only live blocks show a flag.
 */

import type React from 'react';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { LuX } from 'react-icons/lu';
import { Link } from 'react-router-dom';
import { IssueHoverTrigger } from '../ui/IssueHoverCard';
import { deleteLink } from '../../api/issues';
import { errorMessage } from '../../lib/errors';
import { issuePath } from '../../lib/paths';
import { activityKey, linksKey } from '../../lib/queryKeys';
import { showErrorToast, showToast } from '../../lib/toast';
import type { LinkRead, LinkTypeRead } from '../../types/Api';
import { IconButton } from '../ui/button';
import { StatusIcon } from '../ui/StatusIcon';
import RailSection from './RailSection';
import { RelationGlyph } from './RelationGlyphs';

/** Props for IssueRelations. */
export interface IssueRelationsProps {
  workspaceId: string;
  issueId: string;
  slug: string;
  links: LinkRead[];
  canEdit: boolean;
  /** Opens the add relation dialog. */
  onAdd: () => void;
  /** Renders nothing while the section has no content, for a compact panel. */
  hideEmpty?: boolean;
  /** Whether this issue is completed or cancelled, so it no longer blocks. */
  resolved?: boolean;
}

/** The groups in the order they read, each with its heading. */
const GROUPS: { type: LinkTypeRead; heading: string }[] = [
  { type: 'blocked_by', heading: 'Blocked by' },
  { type: 'blocks', heading: 'Blocking' },
  { type: 'relates_to', heading: 'Related' },
  { type: 'duplicate_of', heading: 'Duplicate of' },
  { type: 'duplicated_by', heading: 'Duplicates' },
];

/** Whether a link's far side is completed or cancelled. */
const targetResolved = (link: LinkRead): boolean => {
  const category = link.target_status?.category;
  return category === 'completed' || category === 'cancelled';
};

/**
 * The group a link reads under. A blocking link whose blocker is finished no
 * longer blocks anything, so it moves under Related, as Linear moves it.
 */
const groupOf = (link: LinkRead, resolved: boolean): LinkTypeRead => {
  if (link.type === 'blocked_by' && targetResolved(link)) return 'relates_to';
  if (link.type === 'blocks' && resolved) return 'relates_to';
  return link.type;
};

/** The relations section of the rail. */
export const IssueRelations: React.FC<IssueRelationsProps> = ({
  workspaceId,
  issueId,
  slug,
  links,
  canEdit,
  onAdd,
  hideEmpty = false,
  resolved = false,
}) => {
  const remove = (link: LinkRead): void => {
    deleteLink(workspaceId, issueId, link.link_id)
      .then(() => {
        invalidateQueries([linksKey(issueId), activityKey(issueId)]);
        showToast('Relation removed');
      })
      .catch((failure: unknown) => {
        showErrorToast(
          errorMessage(failure, 'Could not remove that relation.')
        );
      });
  };

  if (links.length === 0 && (hideEmpty || !canEdit)) return null;

  const groups = GROUPS.map((group) => ({
    ...group,
    rows: links.filter((link) => groupOf(link, resolved) === group.type),
  })).filter((group) => group.rows.length > 0);

  return (
    <RailSection
      title="Relations"
      {...(links.length > 0 ? { count: String(links.length) } : {})}
      {...(canEdit ? { add: { label: 'Add relation', onClick: onAdd } } : {})}
    >
      {groups.length === 0 ? (
        <p className="py-1 text-xs text-text-faint">No related issues</p>
      ) : (
        <div className="space-y-2">
          {groups.map((group) => (
            <div key={group.type}>
              <h4 className="flex items-center gap-1.5 py-0.5 text-2xs font-medium text-text-faint">
                <RelationGlyph type={group.type} className="h-3 w-3" />
                {group.heading}
              </h4>
              <ul aria-label={group.heading}>
                {group.rows.map((link) => {
                  const status = link.target_status ?? undefined;
                  return (
                    <li
                      key={link.link_id}
                      className="group/relation -mx-1 flex h-7 items-center gap-1.5 rounded-sm px-1 text-xs transition-colors duration-100 hover:bg-raised has-[a:active]:bg-line"
                    >
                      <StatusIcon
                        status={status}
                        {...(status === undefined ? {} : { name: status.name })}
                      />
                      <IssueHoverTrigger issueKey={link.target_key}>
                        {(hover) => (
                          <Link
                            to={issuePath(slug, link.target_key)}
                            {...hover}
                            data-hover="parent"
                            className="flex min-w-0 flex-1 items-center gap-1.5 rounded-xs"
                          >
                            <span className="shrink-0 font-mono text-text-faint">
                              {link.target_key}
                            </span>
                            <span className="min-w-0 truncate text-text">
                              {link.target_title}
                            </span>
                          </Link>
                        )}
                      </IssueHoverTrigger>
                      {canEdit && (
                        <IconButton
                          label={`Remove relation to ${link.target_key}`}
                          size="sm"
                          className="h-5 w-5 shrink-0 opacity-0 group-focus-within/relation:opacity-100 group-hover/relation:opacity-100 pointer-coarse:opacity-100"
                          onClick={() => {
                            remove(link);
                          }}
                        >
                          <LuX className="h-3 w-3" />
                        </IconButton>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      )}
    </RailSection>
  );
};

export default IssueRelations;
