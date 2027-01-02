/**
 * One issue in full: a centered reading column holding the title, the
 * description, the sub-issues and one timeline of changes and comments, with
 * the compact properties panel beside it. The issue page and the inbox's
 * reading pane both render this, so an issue reads and edits the same way
 * wherever it is opened, and only the frame around it differs: the page puts
 * it in the workspace shell with the list pager, and the pane puts it under
 * its own bar with a link to the full page.
 *
 * Where the frame is too narrow for the panel beside the column, the panel
 * drops between the description and the timeline. The layout follows the
 * frame's own width through a container query rather than the window's, so
 * the same view fits a full page and a pane beside a list. Cmd or Ctrl+I, or
 * the panel button in the bar, hides the panel so the column reads at full
 * width, and the viewer's choice holds on every issue and in the pane. The
 * property keys still open their pickers while it is hidden. On a phone the
 * panel folds behind a Show properties button under the description, so the
 * title and the description come first.
 *
 * As in Linear, a sub-issue names its parent on a line above the title, and
 * an issue with no sub-issues offers an "Add sub-issues" button under the
 * description that opens the section's inline add row.
 *
 * Adding a link, a sub-issue, a relation or a parent opens a dialog from the issue
 * menu, the panel's "+" menu, the command palette or a shortcut. Duplicate
 * issue files a copy and opens it, and Convert to project asks first, then
 * opens the project the issue became. The caller's
 * subscription is read once here and shared by the bell in the bar, the
 * Subscribers section, the shortcut and the palette, so they never disagree. An archived
 * issue still opens here, under a banner that restores it. The supporting
 * lists are read once here and handed down, so the panel and the timeline
 * resolve the same ids without reading them twice.
 *
 * Remind me, from the menu, the palette or H, brings the issue back to the
 * caller's inbox at a moment they pick, and a pending reminder shows above the
 * description with ways to change or cancel it. In a pane beside a list H stays
 * with the list, so the command is reached through the menu and the palette.
 * Print, on the full page, prints the title, one line of properties and the
 * description, with the comment threads as endnotes.
 */

import type React from 'react';
import {
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import type { ReactNode } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { invalidateQueries, usePolledQuery } from '@webbpulse/api-client/react';
import {
  LuArchive,
  LuArchiveRestore,
  LuChevronRight,
  LuClock,
  LuCopy,
  LuCopyPlus,
  LuCornerUpLeft,
  LuEllipsis,
  LuFileText,
  LuFlag,
  LuGitBranch,
  LuHexagon,
  LuHistory,
  LuLink2,
  LuListTree,
  LuMaximize2,
  LuPanelRight,
  LuPlus,
  LuPrinter,
  LuShare2,
  LuSquarePen,
  LuTerminal,
  LuTrash2,
  LuUnlink,
  LuUsers,
  LuX,
} from 'react-icons/lu';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  archiveIssue,
  deleteIssue,
  listLinks,
  restoreIssue,
  unarchiveIssue,
  updateIssue,
} from '../../api/issues';
import { listCycles, listProjects } from '../../api/planning';
import { useAttachFiles } from '../../hooks/useAttachFiles';
import { useAuth } from '../../hooks/useAuth';
import { useIssueRead } from '../../hooks/useIssueRead';
import { useBranchNaming } from '../../hooks/useBranchNaming';
import { useCreateIssue } from '../../hooks/useCreateIssue';
import { useQuoteRequest } from '../../hooks/useQuoteRequest';
import { useIssueChildren } from '../../hooks/useIssueChildren';
import { usePeekIssue } from '../../hooks/usePeekIssue';
import {
  DETAILS_PANEL_KEYS,
  detailsPanelLabel,
  detailsPanelTitle,
  useDetailsPanel,
} from '../../hooks/useDetailsPanel';
import {
  REMIND_ME_KEYS,
  REMIND_ME_LABEL,
  useIssueReminder,
} from '../../hooks/useIssueReminder';
import { useIssueSubscription } from '../../hooks/useIssueSubscription';
import { useProjectMilestones } from '../../hooks/useProjectMilestones';
import { useShortcut } from '../../hooks/useShortcuts';
import { useReadState } from '../../hooks/useReadState';
import { useTeamOptions } from '../../hooks/useTeamOptions';
import { useTeams } from '../../hooks/useTeams';
import { useWorkspace } from '../../hooks/useWorkspace';
import type { ActivityContext } from '../../lib/activityDisplay';
import { canWriteIssues, isTeamAdmin } from '../../lib/capabilities';
import { cn } from '@webbpulse/ui';
import { useWritable } from '../../hooks/useOffline';
import {
  COPY_BRANCH_KEYS,
  COPY_ISSUE_ID_KEYS,
  COPY_ISSUE_MARKDOWN_LABEL,
  COPY_ISSUE_URL_KEYS,
  copyBranchName,
  copyIssueMarkdown,
  copyText,
  issueUrl,
} from '../../lib/copyIssue';
import {
  OPEN_IN_CODING_TOOL_KEYS,
  OPEN_IN_CODING_TOOL_LABEL,
} from '../../lib/codingTools';
import { errorMessage } from '../../lib/errors';
import {
  isUnreadableIssue,
  useRecordRecentIssue,
} from '../../lib/recentIssues';
import {
  parentOfIssue,
  subIssueDialogPresets,
} from '../../lib/subIssueCreation';
import { timestampLabel } from '../../lib/issueDisplay';
import { PRINT_KEYS, PRINT_LABEL, printPage } from '../../lib/print';
import IssuePrintProperties from '../print/IssuePrintProperties';
import {
  CONVERT_TO_PROJECT_LABEL,
  DUPLICATE_AS_DRAFT_LABEL,
  DUPLICATE_ISSUE_LABEL,
  duplicateAsks,
  convertedPath,
  duplicatePath,
  openDuplicateDraft,
  runDuplicate,
} from '../../lib/issueConversion';
import { recordArchive, recordDelete, recordPatch } from '../../lib/issueUndo';
import { embeddedAttachmentIds } from '../../lib/media';
import { reminderLabel } from '../../lib/reminders';
import { useOptimisticRecord } from '../../lib/optimistic';
import { issuePath, teamPath } from '../../lib/paths';
import {
  activityKey,
  childrenKey,
  cyclesKey,
  issueKey,
  linksKey,
  projectsKey,
} from '../../lib/queryKeys';
import { showErrorToast, showToast } from '../../lib/toast';
import { estimateOptionsOf } from '../../lib/validation';
import type {
  IssueRead,
  IssueUpdate,
  LinkType,
  TeamRead,
} from '../../types/Api';
import ShareButton from '../access/ShareButton';
import ReactionBar from '../discussion/ReactionBar';
import ReportContentDialog from '../discussion/ReportContentDialog';
import IssueMediaProvider from '../media/IssueMediaProvider';
import { ErrorAlert } from '../ui/alert';
import { Button, IconButton } from '../ui/button';
import Tooltip from '../ui/tooltip';
import { PresenceAvatars } from '../ui/PresenceAvatars';
import { LINK_CLASS } from '../ui/link';
import Menu, { MenuItem, MenuSeparator, MenuShortcut } from '../ui/menu';
import Spinner from '../ui/spinner';
import { useTruncationTooltip } from '../ui/truncated-text';
import { Toaster } from '../ui/toast';
import AddLinkDialog from './AddLinkDialog';
import AddRelationDialog from './AddRelationDialog';
import DescriptionHistoryDialog, {
  DESCRIPTION_HISTORY_LABEL,
} from './DescriptionHistoryDialog';
import IssueBody from './IssueBody';
import IssuePageCommands from './IssuePageCommands';
import OpenInCodingTool from './OpenInCodingTool';
import IssuePropertiesPanel from './IssuePropertiesPanel';
import { RelationMarkers } from './BlockedMarker';
import { RELATION_COMMANDS } from './RelationGlyphs';
import IssueSubscribeButton from './IssueSubscribeButton';
import RemindMeDialog from './RemindMeDialog';
import FavoriteButton, { FavoriteMenuItem } from '../ui/FavoriteButton';
import { useMediaQuery } from '../../hooks/useMediaQuery';
import { WIDER_THAN_PHONE } from '../planning/TimelineFrame';
import IssueTimeline from './IssueTimeline';
import {
  DocumentLinkContext,
  issueDocumentParent,
} from '../../contexts/DocumentLinkContext';
import IssueTrailNav from './IssueTrailNav';
import MoveIssueDialog, {
  MOVE_ISSUE_KEYS,
  MOVE_ISSUE_LABEL,
} from './MoveIssueDialog';
import ConvertToProjectDialog from './ConvertToProjectDialog';
import DuplicateIssueDialog from './DuplicateIssueDialog';
import SetParentDialog, { SET_PARENT_KEYS } from './SetParentDialog';
import IssueParentLine from './IssueParentLine';
import SubIssues from './SubIssues';
import {
  ARCHIVE_ISSUE_KEYS,
  DELETE_ISSUE_KEYS,
  DeleteIssueKeyContext,
} from './view/propertyKeys';
import {
  CycleListReadSchema,
  ProjectListReadSchema,
} from '../../api/schemas.generated';
import { LinkReadArraySchema } from '../../api/derivedSchemas';

/** How often the issue and its supporting lists are re-read. */
const POLL_MS = 60000;

/** The team link in the bar, in the shared link colour. */
const TEAM_LINK_CLASS = `${LINK_CLASS} truncate font-normal`;

/** The keys for each issue command, shown in the menu and the palette. */
const KEYS = {
  addLink: 'mod+l',
  addSubIssue: 'mod+shift+o',
  archive: ARCHIVE_ISSUE_KEYS,
} as const;

/** Binds one issue command to its keys, which also lists it in the palette. */
const IssueCommand: React.FC<{
  keys: string;
  label: string;
  enabled: boolean;
  onRun: () => void;
}> = ({ keys, label, enabled, onRun }) => {
  useShortcut({
    keys,
    label,
    scope: 'issue',
    group: 'Issue',
    enabled,
    handler: onRun,
  });
  return null;
};

/** Whether two sets hold the same ids. */
const sameIds = (a: Set<string>, b: Set<string>): boolean =>
  a.size === b.size && [...a].every((id) => b.has(id));

/** The pieces a frame lays out: the bar's title and actions, and the view. */
export interface IssueViewParts {
  title: ReactNode;
  /** The issue as plain text, its key and title, for a desktop tab. */
  label: string;
  /** The favorite star a full page shows right after the title; a pane keeps it in its actions. */
  titleAccessory?: ReactNode;
  actions?: ReactNode;
  content: ReactNode;
}

/** Props for IssueView. */
export interface IssueViewProps {
  /** The issue's key, or its id when `lookup` is `'id'`. */
  issueRef: string;
  /** How `issueRef` names the issue. Defaults to the key. */
  lookup?: 'key' | 'id';
  /**
   * Set when the view sits in a pane beside a list rather than on its own
   * page. The bar then links to the full page and closes the pane instead of
   * showing the list pager, and the address is left alone.
   */
  onClose?: () => void;
  /** Lays out the bar and the view, such as inside the workspace shell. */
  frame: (parts: IssueViewParts) => ReactNode;
}

/**
 * The id of the team whose key prefix, current or retired, starts an issue
 * key, so the team's reads can start beside the issue's own read.
 *
 * @param key - The issue key, such as `ENG-12`.
 * @param teams - The workspace's teams.
 * @returns The team's id, or an empty string when no team holds the prefix.
 */
const teamIdForKey = (
  key: string,
  teams: readonly Pick<TeamRead, 'id' | 'key_prefix' | 'retired_key_prefixes'>[]
): string => {
  const prefix = key.slice(0, key.lastIndexOf('-'));
  const team =
    teams.find((candidate) => candidate.key_prefix === prefix) ??
    teams.find((candidate) =>
      (candidate.retired_key_prefixes ?? []).includes(prefix)
    );
  return team?.id ?? '';
};

/** The full view of one issue, inside whatever frame the caller gives it. */
export const IssueView: React.FC<IssueViewProps> = ({
  issueRef,
  lookup = 'key',
  onClose,
  frame,
}) => {
  const params = useParams<{ slug: string }>();
  const { workspace } = useWorkspace();
  const { user } = useAuth();
  const auth = useQueryAuth();
  const createIssue = useCreateIssue();
  const bindsDelete = useContext(DeleteIssueKeyContext);
  const navigate = useNavigate();
  const embedded = onClose !== undefined;
  const slug = params.slug ?? workspace?.slug ?? '';

  const workspaceId = workspace?.id ?? '';
  const [editingBody, setEditingBody] = useState(false);
  const wide = useMediaQuery(WIDER_THAN_PHONE);
  const [sharing, setSharing] = useState(false);

  const { data, error, isLoading } = useIssueRead(
    workspaceId,
    issueRef,
    lookup,
    { intervalMs: POLL_MS, auth }
  );

  const issueId = data?.id ?? (lookup === 'id' ? issueRef : '');
  const {
    value: issue,
    update,
    receive,
  } = useOptimisticRecord<IssueRead, IssueUpdate>(data, {
    write: (patch) => updateIssue(workspaceId, issueId, patch),
    invalidate: [activityKey(issueId)],
  });
  useRecordRecentIssue(workspaceId, user?.id, issueRef, issue, error);

  const { data: teams } = useTeams();
  const keyedTeamId =
    lookup === 'key' ? teamIdForKey(issueRef, teams ?? []) : '';
  const teamId = issue?.team_id ?? keyedTeamId;
  const planningEnabled = workspaceId !== '' && teamId !== '';

  const { milestones } = useProjectMilestones(
    workspaceId,
    issue?.project_id ?? ''
  );

  const options = useTeamOptions(workspaceId, teamId, { parents: true });

  const cyclesQuery = usePolledQuery(
    ({ signal }) => listCycles(workspaceId, { team_id: teamId }, signal),
    {
      parse: CycleListReadSchema,
      intervalMs: POLL_MS,
      enabled: planningEnabled,
      queryKey: cyclesKey(workspaceId, teamId, ''),
      auth,
    }
  );

  const projectsQuery = usePolledQuery(
    ({ signal }) => listProjects(workspaceId, { team_id: teamId }, signal),
    {
      parse: ProjectListReadSchema,
      intervalMs: POLL_MS,
      enabled: planningEnabled,
      queryKey: projectsKey(workspaceId, teamId, ''),
      auth,
    }
  );
  const cycles = cyclesQuery.data;
  const projects = projectsQuery.data;
  const cyclesRead = useReadState('team-cycles', {
    hasData: cycles !== null,
    error: cyclesQuery.error,
    refetch: cyclesQuery.refetch,
  });
  const projectsRead = useReadState('team-projects', {
    hasData: projects !== null,
    error: projectsQuery.error,
    refetch: projectsQuery.refetch,
  });

  const { data: linkRows } = usePolledQuery(
    ({ signal }) => listLinks(workspaceId, issueId, signal),
    {
      parse: LinkReadArraySchema,
      intervalMs: POLL_MS,
      enabled: workspaceId !== '' && issueId !== '',
      queryKey: linksKey(issueId),
      auth,
    }
  );
  const links = useMemo(() => linkRows ?? [], [linkRows]);

  const children = useIssueChildren(workspaceId, issueId);
  const { peekIssue } = usePeekIssue();

  const [hiddenIds, setHiddenIds] = useState<Set<string>>(() => new Set());
  const descriptionQuotes = useQuoteRequest(issue?.id ?? '');
  const onCommentAttachments = useCallback((ids: Set<string>) => {
    setHiddenIds((held) => (sameIds(held, ids) ? held : ids));
  }, []);

  const issueBody = issue?.body;
  const panelHiddenIds = useMemo(() => {
    const embeddedIds = embeddedAttachmentIds(issueBody);
    if (embeddedIds.length === 0) return hiddenIds;
    return new Set([...hiddenIds, ...embeddedIds]);
  }, [hiddenIds, issueBody]);

  const [linkOpen, setLinkOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [relation, setRelation] = useState<LinkType | 'any' | null>(null);
  const [moving, setMoving] = useState(false);
  const [parenting, setParenting] = useState(false);
  const [converting, setConverting] = useState(false);
  const [duplicating, setDuplicating] = useState(false);
  const [composingFor, setComposingFor] = useState<string | null>(null);
  const [reminding, setReminding] = useState(false);
  const [reporting, setReporting] = useState(false);
  const [history, setHistory] = useState(false);
  const [coding, setCoding] = useState(false);

  const canonicalKey = data?.key;
  const redirectRef = useRef(issueRef);
  useEffect(() => {
    const refChanged = redirectRef.current !== issueRef;
    redirectRef.current = issueRef;
    if (refChanged || embedded || lookup !== 'key') return;
    if (canonicalKey !== undefined && canonicalKey !== issueRef) {
      void navigate(issuePath(slug, canonicalKey), { replace: true });
    }
  }, [embedded, lookup, canonicalKey, issueRef, navigate, slug]);

  const attachFiles = useAttachFiles(workspaceId, issueId);
  const subscription = useIssueSubscription(workspaceId, issueId);
  const detailsPanel = useDetailsPanel();
  const [phoneProperties, setPhoneProperties] = useState(false);
  const reminder = useIssueReminder(workspaceId, issueId);
  const teamTip = useTruncationTooltip<HTMLAnchorElement>();
  const remindKeys = embedded ? '' : REMIND_ME_KEYS;

  const team = teams?.find((item) => item.id === teamId);
  const canEdit = useWritable(canWriteIssues(workspace?.role, team?.role));
  const isAdmin = isTeamAdmin(workspace?.role, team?.role);
  const currentUserId = user?.id ?? '';
  const branchNaming = useBranchNaming(options.people, currentUserId);

  const parents = options.parents.filter(
    (candidate) =>
      candidate.id !== issue?.id && candidate.parent_id !== issue?.id
  );

  const context = useMemo<ActivityContext>(
    () => ({
      statuses: options.statuses,
      people: options.people,
      labels: options.labels.map((label) => ({
        id: label.id,
        name: label.name,
      })),
      issues: [
        ...options.parents.map((row) => ({ id: row.id, key: row.key })),
        ...children.rows.map((row) => ({ id: row.id, key: row.key })),
        ...links.map((link) => ({
          id: link.target_issue_id,
          key: link.target_key,
        })),
      ],
      projects: (projects?.projects ?? []).map((project) => ({
        id: project.project_id,
        name: project.name,
      })),
      cycles: (cycles?.cycles ?? []).map((cycle) => ({
        id: cycle.cycle_id,
        name: cycle.name,
      })),
    }),
    [
      options.statuses,
      options.people,
      options.labels,
      options.parents,
      children.rows,
      links,
      projects,
      cycles,
    ]
  );

  const onUpdate = (patch: IssueUpdate): void => {
    const before = issue;
    void update(patch).then((saved) => {
      if (!saved || before === null) return;
      recordPatch(workspaceId, before, patch, {
        invalidate: [issueKey(workspaceId, issueRef)],
        onReverted: ([written]) => {
          if (written !== undefined) receive(written);
        },
      });
    });
  };

  const ready = issue !== null && team !== undefined;
  const canAct = ready && canEdit;

  const removeParent = (): void => {
    if (issue === null || issue.parent_id === null) return;
    onUpdate({ parent_id: null });
  };

  const duplicate = async (): Promise<void> => {
    if (issue === null) return;
    if (duplicateAsks(issue)) {
      setDuplicating(true);
      return;
    }
    const copy = await runDuplicate(workspaceId, issue);
    if (copy !== null) void navigate(duplicatePath(slug, copy));
  };

  const duplicateAsDraft = (): void => {
    if (issue !== null) {
      void openDuplicateDraft(workspaceId, issue.id, createIssue.open);
    }
  };

  const addSubIssue = (): void => {
    if (issue === null) return;
    createIssue.open({
      ...subIssueDialogPresets(parentOfIssue(issue), {
        creatorId: currentUserId,
        ...(children.isLoading || children.hasMore
          ? {}
          : {
              siblingAssigneeIds: children.rows.map((row) => row.assignee_id),
            }),
      }),
      onCreated: () => {
        invalidateQueries([childrenKey(issue.id), activityKey(issue.id)]);
      },
    });
  };

  const removeIssue = async (): Promise<void> => {
    if (issue === null || team === undefined) return;
    try {
      await deleteIssue(workspaceId, issue.id);
    } catch (cause) {
      showErrorToast(errorMessage(cause, 'Could not delete that issue.'));
      return;
    }
    recordDelete(workspaceId, [issue], {
      invalidate: [issueKey(workspaceId, issueRef)],
    });
    if (onClose === undefined) {
      void navigate(teamPath(slug, team.key_prefix));
    } else {
      onClose();
    }
  };

  const archived = issue !== null && (issue.archived_at ?? null) !== null;
  const deleted = issue !== null && (issue.deleted_at ?? null) !== null;

  const restoreFromTrash = async (): Promise<void> => {
    if (issue === null) return;
    try {
      receive(await restoreIssue(workspaceId, issue.id));
    } catch (cause) {
      showErrorToast(errorMessage(cause, 'Could not restore that issue.'));
      return;
    }
    invalidateQueries([issueKey(workspaceId, issueRef), activityKey(issue.id)]);
    showToast(`Restored ${issue.key}`);
  };

  const toggleArchive = async (): Promise<void> => {
    if (issue === null) return;
    const restoring = (issue.archived_at ?? null) !== null;
    try {
      const saved = restoring
        ? await unarchiveIssue(workspaceId, issue.id)
        : await archiveIssue(workspaceId, issue.id);
      receive(saved);
    } catch (cause) {
      showErrorToast(
        errorMessage(
          cause,
          restoring
            ? 'Could not restore that issue.'
            : 'Could not archive that issue.'
        )
      );
      return;
    }
    invalidateQueries([issueKey(workspaceId, issueRef), activityKey(issue.id)]);
    recordArchive(workspaceId, [issue], restoring, {
      invalidate: [issueKey(workspaceId, issueRef)],
      onReverted: ([written]) => {
        if (written !== undefined) receive(written);
      },
    });
  };

  const onMoved = (moved: IssueRead): void => {
    invalidateQueries([issueKey(workspaceId, issueRef), activityKey(moved.id)]);
    if (!embedded) {
      void navigate(issuePath(slug, moved.key), { replace: true });
    }
  };

  const fullPath = issue === null ? '' : issuePath(slug, issue.key);

  const copyIssueId = (): void => {
    if (issue !== null) copyText(issue.key, 'Issue ID copied');
  };

  const copyIssueLink = (): void => {
    const href = embedded
      ? `${globalThis.location.origin}${fullPath}`
      : globalThis.location.href;
    copyText(href, 'Link to the issue copied');
  };

  const shownKey = issue?.key ?? (lookup === 'key' ? issueRef : '');

  const title = (
    <span className="flex min-w-0 items-center gap-1.5">
      {team !== undefined && (
        <>
          <Link
            ref={teamTip.ref}
            to={teamPath(slug, team.key_prefix)}
            className={TEAM_LINK_CLASS}
            {...teamTip.handlers}
          >
            {team.name}
          </Link>
          {teamTip.tip}
          <LuChevronRight
            aria-hidden="true"
            className="h-3.5 w-3.5 shrink-0 text-text-faint"
          />
        </>
      )}
      <span className="shrink-0 font-mono whitespace-nowrap text-text-muted">
        {shownKey}
      </span>
      {issue !== null && <RelationMarkers issue={issue} />}
    </span>
  );

  const favorite =
    issue === null ? undefined : (
      <FavoriteButton
        workspaceId={workspaceId}
        kind="issue"
        targetId={issue.id}
        title={issue.title}
        preview={{ issue_key: issue.key }}
        scope="issue"
      />
    );

  const actions =
    issue === null ? undefined : (
      <div className="flex items-center gap-1">
        <PresenceAvatars
          workspaceId={workspaceId}
          kind="issue"
          id={issue.id}
          editing={editingBody}
          className="mr-1"
        />
        {!embedded && (
          <span className="hidden sm:contents">
            <IssueTrailNav slug={slug} issueKey={issueRef} />
          </span>
        )}
        {embedded && wide && favorite}
        <IssueSubscribeButton subscription={subscription} />
        {wide && (
          <Tooltip text={detailsPanelTitle(detailsPanel.shown)}>
            <Button
              aria-label={detailsPanelLabel(detailsPanel.shown)}
              aria-pressed={detailsPanel.shown}
              size="sm"
              variant="ghost"
              className="w-7 px-0 pointer-coarse:w-11"
              onClick={detailsPanel.toggle}
            >
              <LuPanelRight aria-hidden="true" className="h-4 w-4" />
            </Button>
          </Tooltip>
        )}
        {canEdit && (
          <ShareButton
            workspaceId={workspaceId}
            targetType="issue"
            targetId={issue.id}
            internalUrl={issueUrl(slug, issue.key)}
            {...(wide
              ? {}
              : {
                  open: sharing,
                  onOpenChange: setSharing,
                  showTrigger: false,
                })}
          />
        )}
        <Menu
          label="Issue actions"
          align="end"
          className="min-w-0"
          trigger={(props) => (
            <IconButton label="Issue actions" size="sm" {...props}>
              <LuEllipsis className="h-4 w-4" />
            </IconButton>
          )}
        >
          {!wide && (
            <>
              {embedded && (
                <FavoriteMenuItem
                  workspaceId={workspaceId}
                  kind="issue"
                  targetId={issue.id}
                  title={issue.title}
                  preview={{ issue_key: issue.key }}
                />
              )}
              <MenuItem onSelect={detailsPanel.toggle}>
                <LuPanelRight aria-hidden="true" className="h-3.5 w-3.5" />
                {detailsPanelLabel(detailsPanel.shown)}
              </MenuItem>
              {canEdit && (
                <MenuItem
                  onSelect={() => {
                    setSharing(true);
                  }}
                >
                  <LuShare2 aria-hidden="true" className="h-3.5 w-3.5" />
                  Share…
                </MenuItem>
              )}
              {embedded && (
                <MenuItem to={fullPath}>
                  <LuMaximize2 aria-hidden="true" className="h-3.5 w-3.5" />
                  Open full page
                </MenuItem>
              )}
              <MenuSeparator />
            </>
          )}
          {canAct && (
            <>
              <MenuItem
                onSelect={() => {
                  setLinkOpen(true);
                }}
              >
                <LuLink2 aria-hidden="true" className="h-3.5 w-3.5" />
                Add link
                <MenuShortcut keys={KEYS.addLink} />
              </MenuItem>
              <MenuItem onSelect={addSubIssue}>
                <LuListTree aria-hidden="true" className="h-3.5 w-3.5" />
                Add sub-issue
                <MenuShortcut keys={KEYS.addSubIssue} />
              </MenuItem>
              <MenuItem
                onSelect={() => {
                  setMoving(true);
                }}
              >
                <LuUsers aria-hidden="true" className="h-3.5 w-3.5" />
                {`${MOVE_ISSUE_LABEL}…`}
                <MenuShortcut keys={MOVE_ISSUE_KEYS} />
              </MenuItem>
              <MenuItem
                onSelect={() => {
                  setParenting(true);
                }}
              >
                <LuCornerUpLeft aria-hidden="true" className="h-3.5 w-3.5" />
                Set parent issue…
                <MenuShortcut keys={SET_PARENT_KEYS} />
              </MenuItem>
              {(issue?.parent_id ?? null) !== null && (
                <MenuItem onSelect={removeParent}>
                  <LuUnlink aria-hidden="true" className="h-3.5 w-3.5" />
                  Remove parent
                </MenuItem>
              )}
              <MenuItem
                onSelect={() => {
                  void duplicate();
                }}
              >
                <LuCopyPlus aria-hidden="true" className="h-3.5 w-3.5" />
                {DUPLICATE_ISSUE_LABEL}
              </MenuItem>
              {createIssue.canCreate && (
                <MenuItem onSelect={duplicateAsDraft}>
                  <LuSquarePen aria-hidden="true" className="h-3.5 w-3.5" />
                  {DUPLICATE_AS_DRAFT_LABEL}
                </MenuItem>
              )}
              <MenuItem
                onSelect={() => {
                  setConverting(true);
                }}
              >
                <LuHexagon aria-hidden="true" className="h-3.5 w-3.5" />
                {`${CONVERT_TO_PROJECT_LABEL}…`}
              </MenuItem>
              <MenuSeparator />
              {RELATION_COMMANDS.map((command) => (
                <MenuItem
                  key={command.type}
                  onSelect={() => {
                    setRelation(command.type);
                  }}
                >
                  <command.icon aria-hidden="true" className="h-3.5 w-3.5" />
                  {`${command.label}…`}
                  <MenuShortcut keys={command.keys} />
                </MenuItem>
              ))}
              <MenuSeparator />
              <MenuItem
                onSelect={() => {
                  void toggleArchive();
                }}
              >
                {archived ? (
                  <LuArchiveRestore
                    aria-hidden="true"
                    className="h-3.5 w-3.5"
                  />
                ) : (
                  <LuArchive aria-hidden="true" className="h-3.5 w-3.5" />
                )}
                {archived ? 'Restore issue' : 'Archive issue'}
                <MenuShortcut keys={KEYS.archive} />
              </MenuItem>
              <MenuSeparator />
            </>
          )}
          <MenuItem
            onSelect={() => {
              setReminding(true);
            }}
          >
            <LuClock aria-hidden="true" className="h-3.5 w-3.5" />
            {`${REMIND_ME_LABEL}…`}
            {remindKeys !== '' && <MenuShortcut keys={remindKeys} />}
          </MenuItem>
          <MenuItem
            onSelect={() => {
              setHistory(true);
            }}
          >
            <LuHistory aria-hidden="true" className="h-3.5 w-3.5" />
            {`${DESCRIPTION_HISTORY_LABEL}…`}
          </MenuItem>
          {!embedded && (
            <MenuItem onSelect={printPage}>
              <LuPrinter aria-hidden="true" className="h-3.5 w-3.5" />
              {PRINT_LABEL}
              <MenuShortcut keys={PRINT_KEYS} />
            </MenuItem>
          )}
          <MenuSeparator />
          <MenuItem onSelect={copyIssueId}>
            <LuCopy aria-hidden="true" className="h-3.5 w-3.5" />
            Copy ID
            <MenuShortcut keys={COPY_ISSUE_ID_KEYS} />
          </MenuItem>
          <MenuItem onSelect={copyIssueLink}>
            <LuCopy aria-hidden="true" className="h-3.5 w-3.5" />
            Copy link
            <MenuShortcut keys={COPY_ISSUE_URL_KEYS} />
          </MenuItem>
          <MenuItem
            onSelect={() => {
              if (issue === null) return;
              copyBranchName(
                issue.key,
                issue.title,
                canAct
                  ? {
                      issue,
                      statuses: options.statuses,
                      currentUserId,
                      apply: onUpdate,
                    }
                  : undefined,
                branchNaming
              );
            }}
          >
            <LuGitBranch aria-hidden="true" className="h-3.5 w-3.5" />
            Copy git branch name
            <MenuShortcut keys={COPY_BRANCH_KEYS} />
          </MenuItem>
          <MenuItem
            onSelect={() => {
              if (issue === null) return;
              copyIssueMarkdown(issue, issueUrl(slug, issue.key), {
                statuses: options.statuses,
                labels: options.labels,
                people: options.people,
                projects: projects?.projects ?? [],
                cycles: cycles?.cycles ?? [],
              });
            }}
          >
            <LuFileText aria-hidden="true" className="h-3.5 w-3.5" />
            {COPY_ISSUE_MARKDOWN_LABEL}
          </MenuItem>
          <MenuItem
            onSelect={() => {
              setCoding(true);
            }}
          >
            <LuTerminal aria-hidden="true" className="h-3.5 w-3.5" />
            {`${OPEN_IN_CODING_TOOL_LABEL}…`}
            <MenuShortcut keys={OPEN_IN_CODING_TOOL_KEYS} />
          </MenuItem>
          <MenuSeparator />
          <MenuItem
            onSelect={() => {
              setReporting(true);
            }}
          >
            <LuFlag aria-hidden="true" className="h-3.5 w-3.5" />
            Report…
          </MenuItem>
          {canAct && (
            <>
              <MenuSeparator />
              <MenuItem
                danger
                onSelect={() => {
                  setDeleting(true);
                }}
              >
                <LuTrash2 aria-hidden="true" className="h-3.5 w-3.5" />
                Delete
                {bindsDelete && <MenuShortcut keys={DELETE_ISSUE_KEYS} />}
              </MenuItem>
            </>
          )}
        </Menu>
        {embedded && wide && (
          <Link
            to={fullPath}
            aria-label="Open full page"
            title="Open full page"
            className="inline-flex h-7 w-7 items-center justify-center rounded-sm text-text-muted transition-colors duration-100 hover:bg-raised hover:text-text focus-visible:outline-2 focus-visible:outline-accent"
          >
            <LuMaximize2 aria-hidden="true" className="h-3.5 w-3.5" />
          </Link>
        )}
        {embedded && (
          <IconButton label="Close" size="sm" onClick={onClose}>
            <LuX className="h-4 w-4" />
          </IconButton>
        )}
      </div>
    );

  const hasSubIssues =
    issue !== null && (children.rows.length > 0 || issue.progress.total > 0);
  const composingSubIssues = issue !== null && composingFor === issue.id;
  const showSubIssues = hasSubIssues || composingSubIssues;
  const offerSubIssues =
    issue !== null &&
    !showSubIssues &&
    canAct &&
    !deleted &&
    !archived &&
    !children.isLoading;

  const content = (
    <>
      <Toaster />
      <IssueCommand
        keys={DETAILS_PANEL_KEYS}
        label={detailsPanelLabel(detailsPanel.shown)}
        enabled={issue !== null}
        onRun={detailsPanel.toggle}
      />
      <IssueCommand
        keys={KEYS.addLink}
        label="Add link"
        enabled={canAct}
        onRun={() => {
          setLinkOpen(true);
        }}
      />
      <IssueCommand
        keys={remindKeys}
        label={`${REMIND_ME_LABEL}…`}
        enabled={issue !== null}
        onRun={() => {
          setReminding(true);
        }}
      />
      <IssueCommand
        keys=""
        label={`${DESCRIPTION_HISTORY_LABEL}…`}
        enabled={issue !== null}
        onRun={() => {
          setHistory(true);
        }}
      />
      <IssueCommand
        keys={PRINT_KEYS}
        label={PRINT_LABEL}
        enabled={issue !== null && !embedded}
        onRun={printPage}
      />
      <IssueCommand
        keys={COPY_ISSUE_ID_KEYS}
        label="Copy issue ID"
        enabled={issue !== null}
        onRun={copyIssueId}
      />
      <IssueCommand
        keys={COPY_ISSUE_URL_KEYS}
        label="Copy issue URL"
        enabled={issue !== null}
        onRun={copyIssueLink}
      />
      <IssueCommand
        keys={KEYS.archive}
        label={archived ? 'Restore issue' : 'Archive issue'}
        enabled={canAct}
        onRun={() => {
          void toggleArchive();
        }}
      />
      <IssueCommand
        keys={KEYS.addSubIssue}
        label="Add sub-issue"
        enabled={canAct}
        onRun={addSubIssue}
      />
      <IssueCommand
        keys={SET_PARENT_KEYS}
        label="Set parent issue…"
        enabled={canAct && issue !== null}
        onRun={() => {
          setParenting(true);
        }}
      />
      <IssueCommand
        keys=""
        label="Remove parent"
        enabled={canAct && (issue?.parent_id ?? null) !== null}
        onRun={removeParent}
      />
      <IssueCommand
        keys=""
        label={DUPLICATE_ISSUE_LABEL}
        enabled={canAct}
        onRun={() => {
          void duplicate();
        }}
      />
      <IssueCommand
        keys=""
        label={DUPLICATE_AS_DRAFT_LABEL}
        enabled={canAct && createIssue.canCreate}
        onRun={duplicateAsDraft}
      />
      <IssueCommand
        keys=""
        label={`${CONVERT_TO_PROJECT_LABEL}…`}
        enabled={canAct}
        onRun={() => {
          setConverting(true);
        }}
      />
      <IssueCommand
        keys={MOVE_ISSUE_KEYS}
        label={`${MOVE_ISSUE_LABEL}…`}
        enabled={canAct}
        onRun={() => {
          setMoving(true);
        }}
      />
      {RELATION_COMMANDS.map((command) => (
        <IssueCommand
          key={command.type}
          keys={command.keys}
          label={`${command.label}…`}
          enabled={canAct}
          onRun={() => {
            setRelation(command.type);
          }}
        />
      ))}
      {issue !== null && (
        <OpenInCodingTool
          slug={slug}
          issue={issue}
          branchNaming={branchNaming}
          picking={coding}
          onPickingChange={setCoding}
        />
      )}
      {issue !== null && team !== undefined && (
        <IssuePageCommands
          slug={slug}
          issue={issue}
          statuses={options.statuses}
          labels={options.labels}
          people={options.people}
          projects={projects?.projects ?? []}
          cycles={cycles?.cycles ?? []}
          milestones={milestones}
          estimateScale={team.estimate_scale}
          estimateOptions={estimateOptionsOf(team)}
          currentUserId={currentUserId}
          canEdit={canEdit}
          onUpdate={onUpdate}
          onDelete={removeIssue}
          deleting={deleting}
          onDeletingChange={setDeleting}
          knownIssues={options.parents}
          subIssues={children.rows}
        />
      )}

      {error !== null && (issue === null || isUnreadableIssue(error)) && (
        <div className="px-4 pt-4 lg:px-6">
          <ErrorAlert
            message={errorMessage(error, 'Could not load this issue.')}
          />
        </div>
      )}

      {isLoading || issue === null ? (
        error !== null ? null : (
          <div className="px-4 py-4 lg:px-6">
            <Spinner label="Loading issue" />
          </div>
        )
      ) : (
        <IssueMediaProvider workspaceId={workspaceId} issueId={issue.id}>
          <div className="@container relative min-h-0 flex-1 overflow-y-auto">
            <div className="mx-auto flex w-full max-w-[1024px] flex-col gap-6 px-4 py-6 sm:px-8 @min-[860px]:flex-row @min-[860px]:items-start @min-[860px]:justify-center @min-[860px]:gap-10 @min-[860px]:py-10">
              <div className="contents @min-[860px]:block @min-[860px]:min-w-0 @min-[860px]:max-w-[680px] @min-[860px]:flex-1">
                <div className="order-1 min-w-0 space-y-6">
                  {deleted && (
                    <div
                      role="status"
                      className="flex items-center gap-2 rounded-md border border-line bg-surface px-3 py-2 text-sm text-text-muted"
                    >
                      <LuTrash2
                        aria-hidden="true"
                        className="h-3.5 w-3.5 shrink-0"
                      />
                      <span className="min-w-0 flex-1">
                        Deleted {timestampLabel(issue.deleted_at ?? '')}. It
                        stays in the team&apos;s trash for 30 days before it is
                        deleted permanently.
                      </span>
                      {canAct && (
                        <button
                          type="button"
                          className={LINK_CLASS}
                          onClick={() => {
                            void restoreFromTrash();
                          }}
                        >
                          Restore
                        </button>
                      )}
                    </div>
                  )}
                  {archived && (
                    <div
                      role="status"
                      className="flex items-center gap-2 rounded-md border border-line bg-surface px-3 py-2 text-sm text-text-muted"
                    >
                      <LuArchive
                        aria-hidden="true"
                        className="h-3.5 w-3.5 shrink-0"
                      />
                      <span className="min-w-0 flex-1">
                        Archived {timestampLabel(issue.archived_at ?? '')}. It
                        is hidden from lists and boards.
                      </span>
                      {canAct && (
                        <button
                          type="button"
                          className={LINK_CLASS}
                          onClick={() => {
                            void toggleArchive();
                          }}
                        >
                          Restore
                        </button>
                      )}
                    </div>
                  )}
                  {reminder.reminder !== null && (
                    <div
                      role="status"
                      className="flex items-center gap-2 rounded-md border border-line bg-surface px-3 py-2 text-sm text-text-muted"
                    >
                      <LuClock
                        aria-hidden="true"
                        className="h-3.5 w-3.5 shrink-0"
                      />
                      <span className="min-w-0 flex-1">
                        Reminder set for{' '}
                        {reminderLabel(reminder.reminder.remind_at)}.
                      </span>
                      <button
                        type="button"
                        className={LINK_CLASS}
                        onClick={() => {
                          setReminding(true);
                        }}
                      >
                        Change
                      </button>
                      <button
                        type="button"
                        className={LINK_CLASS}
                        onClick={reminder.cancel}
                      >
                        Cancel reminder
                      </button>
                    </div>
                  )}
                  <IssuePrintProperties
                    issue={issue}
                    teamName={team?.name}
                    statuses={options.statuses}
                    labels={options.labels}
                    people={options.people}
                  />
                  {issue.parent_id !== null && (
                    <IssueParentLine
                      workspaceId={workspaceId}
                      slug={slug}
                      parentId={issue.parent_id}
                      known={options.parents}
                      statuses={options.statuses}
                    />
                  )}
                  <IssueBody
                    workspaceId={workspaceId}
                    issue={issue}
                    canEdit={canEdit}
                    onSaved={receive}
                    people={options.people}
                    onDropFiles={attachFiles}
                    canComment={canEdit}
                    onEditingChange={setEditingBody}
                    {...(canEdit ? { onQuote: descriptionQuotes.ask } : {})}
                  />

                  <ReactionBar
                    workspaceId={workspaceId}
                    targetId={issue.id}
                    targetKind="issue"
                    canReact={canEdit}
                  />

                  {showSubIssues && (
                    <SubIssues
                      workspaceId={workspaceId}
                      slug={slug}
                      parent={issue}
                      rows={children.rows}
                      isLoading={children.isLoading}
                      error={children.error}
                      progress={issue.progress}
                      statuses={options.statuses}
                      people={options.people}
                      canEdit={canAct}
                      currentUserId={currentUserId}
                      onPeekRow={peekIssue}
                      startAdding={composingSubIssues && !hasSubIssues}
                      onAddDone={(createdAny) => {
                        if (!createdAny) setComposingFor(null);
                      }}
                    />
                  )}
                  {offerSubIssues && (
                    <button
                      type="button"
                      className="-mt-3 flex h-7 items-center gap-1.5 rounded-md px-2 text-xs text-text-muted transition-colors duration-100 hover:bg-raised hover:text-text print:hidden"
                      onClick={() => {
                        setComposingFor(issue.id);
                      }}
                    >
                      <LuPlus aria-hidden="true" className="h-3.5 w-3.5" />
                      Add sub-issues
                    </button>
                  )}
                </div>

                <div className="order-3 min-w-0 border-t border-line pt-6 @min-[860px]:mt-8">
                  <DocumentLinkContext.Provider
                    value={issueDocumentParent(issue.project_id)}
                  >
                    <IssueTimeline
                      workspaceId={workspaceId}
                      issueId={issue.id}
                      currentUserId={currentUserId}
                      canComment={canEdit}
                      isAdmin={isAdmin}
                      context={context}
                      slug={slug}
                      teamKeyPrefix={team?.key_prefix ?? ''}
                      onCommentAttachments={onCommentAttachments}
                      quote={descriptionQuotes.request}
                    />
                  </DocumentLinkContext.Provider>
                </div>
              </div>

              {team !== undefined && detailsPanel.shown && (
                <button
                  type="button"
                  aria-expanded={phoneProperties}
                  className="screen-only order-2 flex h-9 items-center gap-1.5 rounded-lg border border-line bg-surface px-3 text-sm text-text-muted hover:text-text sm:hidden"
                  onClick={() => {
                    setPhoneProperties((open) => !open);
                  }}
                >
                  <LuChevronRight
                    aria-hidden="true"
                    className={cn(
                      'h-3.5 w-3.5 transition-transform',
                      phoneProperties && 'rotate-90'
                    )}
                  />
                  {phoneProperties ? 'Hide properties' : 'Show properties'}
                </button>
              )}
              {team !== undefined && detailsPanel.shown && (
                <IssuePropertiesPanel
                  className={cn(
                    'screen-only order-2 @min-[860px]:sticky @min-[860px]:top-6 @min-[860px]:max-h-[calc(100dvh-8rem)] @min-[860px]:w-60 @min-[860px]:overflow-y-auto',
                    !phoneProperties && 'max-sm:hidden'
                  )}
                  workspaceId={workspaceId}
                  slug={slug}
                  issue={issue}
                  team={team}
                  teams={teams ?? []}
                  estimateOptions={estimateOptionsOf(team)}
                  statuses={options.statuses}
                  labels={options.labels}
                  people={options.people}
                  parents={parents}
                  projects={projects?.projects ?? []}
                  cycles={cycles?.cycles ?? []}
                  reads={{
                    lists: options.read,
                    projects: projectsRead,
                    cycles: cyclesRead,
                  }}
                  links={links}
                  canEdit={canEdit}
                  canAct={canAct}
                  isAdmin={isAdmin}
                  currentUserId={currentUserId}
                  hiddenIds={panelHiddenIds}
                  onUpdate={onUpdate}
                  {...(isAdmin ? { onCreateLabel: options.createLabel } : {})}
                  onMove={() => {
                    setMoving(true);
                  }}
                  onAddSubIssue={addSubIssue}
                  onAddRelation={() => {
                    setRelation('any');
                  }}
                  onAddLink={() => {
                    setLinkOpen(true);
                  }}
                  onAttachFiles={attachFiles}
                  subscription={subscription}
                />
              )}
            </div>

            {parenting && (
              <SetParentDialog
                issues={[issue]}
                onPick={(parentId) => {
                  onUpdate({ parent_id: parentId });
                }}
                onClose={() => {
                  setParenting(false);
                }}
              />
            )}
            {duplicating && (
              <DuplicateIssueDialog
                workspaceId={workspaceId}
                issue={issue}
                onClose={() => {
                  setDuplicating(false);
                }}
                onDuplicated={(copy) => {
                  void navigate(duplicatePath(slug, copy));
                }}
              />
            )}
            {converting && (
              <ConvertToProjectDialog
                workspaceId={workspaceId}
                issue={issue}
                onClose={() => {
                  setConverting(false);
                }}
                onConverted={(result) => {
                  void navigate(convertedPath(slug, result, team?.key_prefix));
                }}
              />
            )}
            <MoveIssueDialog
              open={moving}
              workspaceId={workspaceId}
              workspaceRole={workspace?.role}
              issues={[issue]}
              teams={teams ?? []}
              onClose={() => {
                setMoving(false);
              }}
              onMoved={([moved]) => {
                if (moved !== undefined) onMoved(moved);
              }}
            />
            <RemindMeDialog
              open={reminding}
              subject={issue.key}
              reminder={reminder}
              onClose={() => {
                setReminding(false);
              }}
            />
            {reporting && (
              <ReportContentDialog
                workspaceId={workspaceId}
                target={{ target_id: issue.id, target_kind: 'issue' }}
                onClose={() => {
                  setReporting(false);
                }}
              />
            )}
            {history && (
              <DescriptionHistoryDialog
                workspaceId={workspaceId}
                issue={issue}
                people={options.people}
                canEdit={canAct}
                onRestored={(saved) => {
                  receive(saved);
                  invalidateQueries([issueKey(workspaceId, issueRef)]);
                }}
                onClose={() => {
                  setHistory(false);
                }}
              />
            )}
            <AddLinkDialog
              workspaceId={workspaceId}
              issueId={issue.id}
              open={linkOpen}
              onClose={() => {
                setLinkOpen(false);
              }}
            />
            <AddRelationDialog
              workspaceId={workspaceId}
              issueId={issue.id}
              open={relation !== null}
              {...(relation === null || relation === 'any'
                ? {}
                : { initialType: relation })}
              onClose={() => {
                setRelation(null);
              }}
              onLinked={() => {
                invalidateQueries(issueKey(workspaceId, issueRef));
              }}
            />
          </div>
        </IssueMediaProvider>
      )}
    </>
  );

  return (
    <>
      {frame({
        title,
        label: issue === null ? shownKey : `${issue.key} ${issue.title}`,
        ...(actions === undefined ? {} : { actions }),
        ...(embedded || favorite === undefined
          ? {}
          : { titleAccessory: favorite }),
        content,
      })}
    </>
  );
};

export default IssueView;
