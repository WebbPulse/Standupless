/**
 * The issue's activity: every recorded change and every comment thread in one
 * list, oldest at the top and newest at the bottom, with the comment box below
 * the newest entry. Changes read as one short line with a glyph, the actor and
 * a relative time; runs of the same kind by the same actor, such as a push that
 * names the issue in several commits, collapse into one line that expands.
 * Rapid repeated changes to one property read as a single change, and a long
 * stretch of history between comments folds behind a "Show N more" row.
 *
 * Both lists are cursor paged newest first on the server. Comments are read to
 * the end, because a thread missing its root reads wrong; activity loads older
 * pages on request from the top, where older entries belong.
 *
 * The open threads pinned to passages of the description are reported to the
 * issue's anchored threads, so the description can highlight their passages.
 *
 * A filter in the header shows all activity or comments only. The choice is
 * saved to the account, so it follows the person to every issue and device.
 * A print leaves the timeline out and lists the open threads as endnotes.
 */

import type React from 'react';
import { useCallback, useEffect, useId, useMemo, useState } from 'react';
import {
  LuBox,
  LuCalendar,
  LuCheck,
  LuChevronDown,
  LuChevronRight,
  LuChevronsUpDown,
  LuCircleDot,
  LuCirclePlus,
  LuFileText,
  LuGitCommitHorizontal,
  LuHash,
  LuLink2,
  LuListTree,
  LuMessageSquareText,
  LuNetwork,
  LuPencil,
  LuRefreshCcw,
  LuSignalHigh,
  LuTag,
  LuUserRound,
  LuUsers,
} from 'react-icons/lu';
import type { IconType } from 'react-icons';
import { Link } from 'react-router-dom';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { appendComments, listComments } from '../../api/discussion';
import { appendActivity, listActivity } from '../../api/issues';
import { updatePreferences } from '../../api/notifications';
import { useAuth } from '../../hooks/useAuth';
import { useMentionAgents } from '../../contexts/MentionMembersContextDefinition';
import {
  useIssueAgentSessions,
  useWorkspaceAgents,
} from '../../hooks/useAgentSessions';
import { usePassageThreads } from '../../contexts/PassageThreadsContextDefinition';
import { useCursorPages, type CursorPage } from '../../hooks/useCursorPages';
import { useLinkedComment } from '../../hooks/useLinkedComment';
import type { QuoteRequest } from '../../hooks/useQuoteRequest';
import { useThreadTargets } from '../../hooks/useThreadTargets';
import {
  groupSentence,
  shortSha,
  type ActivityContext,
  type ActivityIcon,
  type ActivityPart,
} from '../../lib/activityDisplay';
import { withSessions } from '../../lib/agentSessionDisplay';
import { errorMessage } from '../../lib/errors';
import { viaLabel } from '../../lib/changeSource';
import {
  actorLabel,
  avatarOf,
  isAgentActor,
  withAgents,
  type Assignable,
} from '../../lib/issuePeople';
import {
  anchoredThreads,
  buildTimeline,
  commentAttachmentIds,
  foldLongRuns,
  type TimelineEvent,
  type TimelineFold,
  type TimelineGroup,
} from '../../lib/issueTimeline';
import { cyclePath, issuePath, projectPath } from '../../lib/paths';
import {
  activityKey,
  commentsKey,
  CURRENT_USER_KEY,
} from '../../lib/queryKeys';
import { showErrorToast } from '../../lib/toast';
import type {
  ActivityFilter,
  ActivityRead,
  CommentRead,
} from '../../types/Api';
import AgentBadge from '../agents/AgentBadge';
import AgentSessionCard from '../agents/AgentSessionCard';
import CommentCard from '../discussion/CommentCard';
import CommentComposer from '../discussion/CommentComposer';
import PrintEndnotes from '../print/PrintEndnotes';
import { ErrorAlert } from '../ui/alert';
import Avatar from '../ui/avatar';
import Menu, { MenuItem } from '../ui/menu';
import { StatusIcon } from '../ui/StatusIcon';
import RelativeTime from '../ui/relative-time';
import Skeleton from '../ui/skeleton';
import {
  ActivityReadSchema,
  CommentReadSchema,
} from '../../api/schemas.generated';

/** Gives each part of a sentence a key built from its place and content. */
const keyedParts = (
  parts: ActivityPart[]
): { id: string; part: ActivityPart }[] =>
  parts.map((part, place) => ({
    id: `${String(place)}-${part.type === 'text' ? part.value : part.id}`,
    part,
  }));

/** Props for IssueTimeline. */
export interface IssueTimelineProps {
  workspaceId: string;
  issueId: string;
  currentUserId: string;
  canComment: boolean;
  isAdmin: boolean;
  /** The lists entries resolve their ids against. */
  context: ActivityContext;
  /** The workspace slug and team key prefix, to link what entries name. */
  slug: string;
  teamKeyPrefix: string;
  /** Hears the attachment ids the loaded comments show, to keep them off the issue's own row. */
  onCommentAttachments?: (ids: Set<string>) => void;
  /** A passage of the description to quote into the comment box. */
  quote?: QuoteRequest | null;
}

/** How many rows one page asks for. */
const PAGE_SIZE = 50;

/** How often the newest page of each list is re-read. */
const ACTIVITY_POLL_MS = 60000;
const COMMENTS_POLL_MS = 20000;

/** The filter choices, in menu order, with the words each reads as. */
const FILTERS: { value: ActivityFilter; label: string }[] = [
  { value: 'all', label: 'All activity' },
  { value: 'comments', label: 'Comments only' },
];

/** The header control that picks what the timeline shows. */
const FilterMenu: React.FC<{
  value: ActivityFilter;
  onChange: (value: ActivityFilter) => void;
}> = ({ value, onChange }) => {
  const current = FILTERS.find((option) => option.value === value);
  return (
    <Menu
      label="Filter activity"
      align="end"
      trigger={(props) => (
        <button
          type="button"
          aria-label={`Filter activity: ${current?.label ?? 'All activity'}`}
          className="inline-flex items-center gap-1 rounded-xs px-1 text-xs text-text-faint hover:text-text"
          {...props}
        >
          {current?.label ?? 'All activity'}
          <LuChevronDown aria-hidden="true" className="h-3 w-3" />
        </button>
      )}
    >
      {FILTERS.map((option) => (
        <MenuItem
          key={option.value}
          onSelect={() => {
            onChange(option.value);
          }}
        >
          <span className="flex-1">{option.label}</span>
          <LuCheck
            aria-hidden="true"
            className={
              option.value === value
                ? 'h-3.5 w-3.5 text-text'
                : 'invisible h-3.5 w-3.5'
            }
          />
        </MenuItem>
      ))}
    </Menu>
  );
};

/** The saved activity filter, with a change that saves the new one to the account. */
const useActivityFilter = (): [
  ActivityFilter,
  (value: ActivityFilter) => void,
] => {
  const { user, login } = useAuth();
  const [chosen, setChosen] = useState<ActivityFilter | null>(null);
  const filter = chosen ?? user?.activity_filter ?? 'all';
  const change = useCallback(
    (next: ActivityFilter): void => {
      setChosen(next);
      if (user === null || user.activity_filter === next) return;
      void updatePreferences({ activity_filter: next })
        .then((answer) => {
          login(answer);
          invalidateQueries(CURRENT_USER_KEY);
        })
        .catch(() => {
          showErrorToast('Could not save the activity filter to your account.');
        });
    },
    [user, login]
  );
  return [filter, change];
};

/** The glyph each kind of entry is drawn with. */
const ICONS: Record<ActivityIcon, IconType> = {
  created: LuCirclePlus,
  status: LuCircleDot,
  assignee: LuUserRound,
  priority: LuSignalHigh,
  labels: LuTag,
  title: LuPencil,
  description: LuFileText,
  estimate: LuHash,
  date: LuCalendar,
  parent: LuListTree,
  cycle: LuRefreshCcw,
  project: LuBox,
  commit: LuGitCommitHorizontal,
  relation: LuLink2,
  child: LuNetwork,
  team: LuUsers,
  thread: LuMessageSquareText,
  other: LuPencil,
};

/** The glyph column every event row shares, lined up with the comment avatars. */
const Glyph: React.FC<{
  icon: ActivityIcon;
  actor: string;
  avatar: string | null;
  human: boolean;
}> = ({ icon, actor, avatar, human }) => {
  if (human && (icon === 'created' || icon === 'assignee')) {
    return <Avatar name={actor} src={avatar} size="xs" />;
  }
  const Icon = ICONS[icon];
  return <Icon aria-hidden="true" className="h-3.5 w-3.5 text-text-faint" />;
};

/** Where the entries link what they name. */
interface Linker {
  slug: string;
  teamKeyPrefix: string;
}

/** The class a named thing reads in, linked or not. */
const NAMED_CLASS = 'font-medium text-text';

/** One piece of an entry's sentence, linked where it names something. */
const Part: React.FC<{ part: ActivityPart; linker: Linker }> = ({
  part,
  linker,
}) => {
  if (part.type === 'text') return <>{part.value}</>;
  if (part.type === 'link') {
    return (
      <a
        href={part.href}
        target="_blank"
        rel="noopener noreferrer"
        className={`${NAMED_CLASS} rounded-xs hover:underline`}
      >
        {part.name}
      </a>
    );
  }
  if (part.type === 'status') {
    return (
      <span className="inline-flex items-center gap-1 align-bottom">
        <StatusIcon look={part.look} />
        <span className={NAMED_CLASS}>{part.name}</span>
      </span>
    );
  }
  const to =
    part.kind === 'project'
      ? projectPath(linker.slug, { project_id: part.id, name: part.name })
      : part.kind === 'cycle' && linker.teamKeyPrefix !== ''
        ? cyclePath(linker.slug, linker.teamKeyPrefix, part.id)
        : part.kind === 'issue'
          ? issuePath(linker.slug, part.name)
          : null;
  if (to === null || linker.slug === '') {
    return <span className={NAMED_CLASS}>{part.name}</span>;
  }
  return (
    <Link to={to} className={`${NAMED_CLASS} rounded-xs hover:underline`}>
      {part.name}
    </Link>
  );
};

/** The short sha, linked to the commit when the push gave a URL. */
const CommitLink: React.FC<{ sha: string; url: string; message: string }> = ({
  sha,
  url,
  message,
}) => {
  const label = (
    <code className="font-mono text-xs text-text-muted">{shortSha(sha)}</code>
  );
  return (
    <>
      {url === '' ? (
        label
      ) : (
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          className="rounded-xs hover:underline"
        >
          {label}
        </a>
      )}
      {message !== '' && (
        <span className="truncate text-text-faint"> {message}</span>
      )}
    </>
  );
};

/** The "via MCP" words an event sentence ends with, or nothing for the web. */
const Via: React.FC<{ source: ActivityRead['source'] }> = ({ source }) => {
  const label = viaLabel(source);
  if (label === null) return null;
  return <span className="text-text-faint"> {label}</span>;
};

/** One event line. */
const EventRow: React.FC<{
  event: TimelineEvent;
  people: Assignable[];
  linker: Linker;
  nested?: boolean;
}> = ({ event, people, linker, nested = false }) => {
  const { entry, description } = event;
  const actor = actorLabel(entry.actor_kind, entry.actor_id, people);
  const agent = isAgentActor(entry.actor_kind, entry.actor_id, people);
  return (
    <li
      className={
        nested
          ? 'relative flex min-h-6 items-center gap-2'
          : 'relative flex min-h-7 items-center gap-3'
      }
    >
      <span className="relative z-10 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-bg">
        <Glyph
          icon={description.icon}
          actor={actor}
          avatar={avatarOf(entry.actor_id, people)}
          human={entry.actor_kind === 'user'}
        />
      </span>
      <p className="min-w-0 flex-1 truncate text-xs text-text-muted">
        <span className="font-medium text-text">{actor}</span>{' '}
        {agent && (
          <>
            <AgentBadge className="align-middle" />{' '}
          </>
        )}
        {keyedParts(description.parts).map(({ id, part }) => (
          <Part key={id} part={part} linker={linker} />
        ))}
        {description.commit !== undefined && (
          <>
            {' '}
            <CommitLink
              sha={description.commit.sha}
              url={description.commit.url}
              message={description.commit.message}
            />
          </>
        )}
        <Via source={entry.source} />
        <span className="text-text-faint"> · </span>
        <RelativeTime value={entry.created_at} />
      </p>
    </li>
  );
};

/** A collapsed run, which expands to the entries inside it. */
const GroupRow: React.FC<{
  group: TimelineGroup;
  people: Assignable[];
  linker: Linker;
}> = ({ group, people, linker }) => {
  const [open, setOpen] = useState(false);
  const head = group.events[0];
  const tail = group.events[group.events.length - 1];
  if (head === undefined || tail === undefined) return null;
  const actor = actorLabel(head.entry.actor_kind, head.entry.actor_id, people);
  const agent = isAgentActor(
    head.entry.actor_kind,
    head.entry.actor_id,
    people
  );
  const Chevron = open ? LuChevronDown : LuChevronRight;
  return (
    <li className="relative">
      <div className="flex min-h-7 items-center gap-3">
        <span className="relative z-10 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-bg">
          <Glyph
            icon={head.description.icon}
            actor={actor}
            avatar={avatarOf(head.entry.actor_id, people)}
            human={head.entry.actor_kind === 'user'}
          />
        </span>
        <p className="min-w-0 flex-1 truncate text-xs text-text-muted">
          <span className="font-medium text-text">{actor}</span>{' '}
          {agent && (
            <>
              <AgentBadge className="align-middle" />{' '}
            </>
          )}
          {groupSentence(group.group, group.events.length)}{' '}
          <button
            type="button"
            aria-expanded={open}
            className="inline-flex items-center gap-0.5 rounded-xs text-text-faint hover:text-text"
            onClick={() => {
              setOpen((value) => !value);
            }}
          >
            <Chevron aria-hidden="true" className="h-3 w-3" />
            {open ? 'Hide' : 'Show'}
          </button>
          <Via source={head.entry.source} />
          <span className="text-text-faint"> · </span>
          <RelativeTime value={tail.entry.created_at} />
        </p>
      </div>
      {open && (
        <ul className="mt-0.5 mb-1 ml-8 space-y-0.5">
          {group.events.map((event) => (
            <EventRow
              key={event.id}
              event={event}
              people={people}
              linker={linker}
              nested
            />
          ))}
        </ul>
      )}
    </li>
  );
};

/** The row standing in for the folded middle of a long stretch of history. */
const FoldRow: React.FC<{ fold: TimelineFold; onOpen: () => void }> = ({
  fold,
  onOpen,
}) => {
  const count = fold.items.reduce(
    (total, item) => total + (item.type === 'group' ? item.events.length : 1),
    0
  );
  return (
    <li className="relative flex min-h-7 items-center gap-3">
      <span className="relative z-10 flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-bg">
        <LuChevronsUpDown
          aria-hidden="true"
          className="h-3.5 w-3.5 text-text-faint"
        />
      </span>
      <button
        type="button"
        aria-expanded={false}
        className="rounded-xs text-xs text-text-faint hover:text-text"
        onClick={onOpen}
      >
        {`Show ${String(count)} more ${count === 1 ? 'event' : 'events'}`}
      </button>
    </li>
  );
};

/** Reads both lists and renders them as one timeline. */
export const IssueTimeline: React.FC<IssueTimelineProps> = ({
  workspaceId,
  issueId,
  currentUserId,
  canComment,
  isAdmin,
  context,
  slug,
  teamKeyPrefix,
  onCommentAttachments,
  quote = null,
}) => {
  const linker = useMemo(
    () => ({ slug, teamKeyPrefix }),
    [slug, teamKeyPrefix]
  );
  const enabled = workspaceId !== '' && issueId !== '';
  const threadTargets = useThreadTargets(
    workspaceId,
    issueId,
    enabled && canComment
  );

  const readActivity = useCallback(
    async (
      cursor: string | undefined,
      signal?: AbortSignal
    ): Promise<CursorPage<ActivityRead>> => {
      const page = await listActivity(
        workspaceId,
        issueId,
        { limit: PAGE_SIZE, ...(cursor === undefined ? {} : { cursor }) },
        signal
      );
      return { rows: page.activity, nextCursor: page.next_cursor };
    },
    [workspaceId, issueId]
  );

  const mergeActivity = useCallback(
    (held: ActivityRead[], incoming: ActivityRead[]): ActivityRead[] =>
      appendActivity(held, { activity: incoming, next_cursor: null }),
    []
  );

  const readComments = useCallback(
    async (
      cursor: string | undefined,
      signal?: AbortSignal
    ): Promise<CursorPage<CommentRead>> => {
      const page = await listComments(
        workspaceId,
        issueId,
        { limit: PAGE_SIZE, ...(cursor === undefined ? {} : { cursor }) },
        signal
      );
      return { rows: page.comments, nextCursor: page.next_cursor };
    },
    [workspaceId, issueId]
  );

  const mergeComments = useCallback(
    (held: CommentRead[], incoming: CommentRead[]): CommentRead[] =>
      appendComments(held, incoming),
    []
  );

  const activity = useCursorPages(readActivity, mergeActivity, {
    row: ActivityReadSchema,
    queryKey: activityKey(issueId),
    enabled,
    intervalMs: ACTIVITY_POLL_MS,
  });

  const comments = useCursorPages(readComments, mergeComments, {
    row: CommentReadSchema,
    queryKey: commentsKey(issueId),
    enabled,
    intervalMs: COMMENTS_POLL_MS,
  });

  const {
    hasMore: moreComments,
    isPaging: pagingComments,
    isLoading: loadingComments,
    loadMore: loadMoreComments,
  } = comments;

  useEffect(() => {
    if (moreComments && !pagingComments && !loadingComments) {
      loadMoreComments();
    }
  }, [moreComments, pagingComments, loadingComments, loadMoreComments]);

  const [filter, setFilter] = useActivityFilter();
  const commentsOnly = filter === 'comments';

  const [opened, setOpened] = useState<{ issueId: string; ids: Set<string> }>(
    () => ({ issueId, ids: new Set() })
  );
  const expanded = useMemo(
    () => (opened.issueId === issueId ? opened.ids : new Set<string>()),
    [opened, issueId]
  );
  const openFold = useCallback(
    (id: string): void => {
      setOpened((current) => ({
        issueId,
        ids: new Set([...(current.issueId === issueId ? current.ids : []), id]),
      }));
    },
    [issueId]
  );

  const items = useMemo(
    () =>
      foldLongRuns(
        buildTimeline(
          commentsOnly ? [] : activity.rows,
          comments.rows,
          context
        ),
        expanded
      ),
    [commentsOnly, activity.rows, comments.rows, context, expanded]
  );

  const sessions = useIssueAgentSessions(workspaceId, issueId, enabled).data;
  const sessionAgents = useWorkspaceAgents(
    workspaceId,
    enabled && sessions.length > 0
  ).data;
  const rows = useMemo(() => withSessions(items, sessions), [items, sessions]);

  const older = commentsOnly
    ? {
        hasMore: comments.hasMore,
        isPaging: comments.isPaging,
        loadMore: comments.loadMore,
        idle: 'Show older comments',
        busy: 'Loading older comments',
      }
    : {
        hasMore: activity.hasMore,
        isPaging: activity.isPaging,
        loadMore: activity.loadMore,
        idle: 'Show older activity',
        busy: 'Loading older activity',
      };

  useEffect(() => {
    onCommentAttachments?.(commentAttachmentIds(comments.rows));
  }, [comments.rows, onCommentAttachments]);

  const reportThreads = usePassageThreads()?.setThreads;
  useEffect(() => {
    reportThreads?.(anchoredThreads(comments.rows));
  }, [comments.rows, reportThreads]);

  useLinkedComment(comments.rows);

  const agents = useMentionAgents();
  const actors = useMemo(
    () => withAgents(context.people, agents),
    [context.people, agents]
  );

  const loading = commentsOnly
    ? comments.isLoading
    : activity.isLoading || comments.isLoading;
  const headingId = useId();

  return (
    <>
      <section aria-labelledby={headingId} className="screen-only space-y-4">
        <div className="flex items-center justify-between gap-2">
          <h2 id={headingId} className="text-sm font-semibold text-text">
            Activity
          </h2>
          <FilterMenu value={filter} onChange={setFilter} />
        </div>

        {!commentsOnly && activity.error !== null && (
          <ErrorAlert
            message={errorMessage(
              activity.error,
              'Could not load the activity.'
            )}
          />
        )}
        {comments.error !== null && (
          <ErrorAlert
            message={errorMessage(
              comments.error,
              'Could not load the comments.'
            )}
          />
        )}

        {loading ? (
          <div
            role="status"
            aria-busy="true"
            aria-label="Loading activity"
            className="space-y-3"
          >
            {[0, 1, 2].map((index) => (
              <div key={index} className="flex items-center gap-3">
                <Skeleton className="h-5 w-5 shrink-0 rounded-full" />
                <Skeleton className={index === 1 ? 'h-3 w-1/2' : 'h-3 w-1/3'} />
              </div>
            ))}
          </div>
        ) : commentsOnly && rows.length === 0 && !older.hasMore ? (
          <p className="py-2 text-xs text-text-faint">No comments yet</p>
        ) : (
          <ol aria-label="Timeline" className="relative space-y-1">
            <span
              aria-hidden="true"
              className="absolute top-2 bottom-2 left-2.5 w-px bg-line"
            />
            {older.hasMore && (
              <li className="relative flex min-h-7 items-center gap-3">
                <span className="relative z-10 h-5 w-5 shrink-0 rounded-full bg-bg" />
                <button
                  type="button"
                  disabled={older.isPaging}
                  className="rounded-xs text-xs text-text-faint hover:text-text disabled:opacity-50"
                  onClick={older.loadMore}
                >
                  {older.isPaging ? older.busy : older.idle}
                </button>
              </li>
            )}
            {rows.map((item) => {
              if (item.type === 'session') {
                return (
                  <li
                    key={item.id}
                    className="relative z-10 py-2 has-[[role=dialog]]:z-50 has-[[role=menu]]:z-50"
                  >
                    <AgentSessionCard
                      workspaceId={workspaceId}
                      session={item.session}
                      agent={sessionAgents.find(
                        (agent) => agent.id === item.session.agent_id
                      )}
                      people={context.people}
                      canComment={canComment}
                    />
                  </li>
                );
              }
              if (item.type === 'event') {
                return (
                  <EventRow
                    key={item.id}
                    event={item}
                    people={actors}
                    linker={linker}
                  />
                );
              }
              if (item.type === 'fold') {
                return (
                  <FoldRow
                    key={item.id}
                    fold={item}
                    onOpen={() => {
                      openFold(item.id);
                    }}
                  />
                );
              }
              if (item.type === 'group') {
                return (
                  <GroupRow
                    key={item.id}
                    group={item}
                    people={actors}
                    linker={linker}
                  />
                );
              }
              return (
                <li
                  key={item.id}
                  className="relative z-10 py-2 has-[[role=dialog]]:z-50 has-[[role=menu]]:z-50"
                >
                  <CommentCard
                    comment={item.comment}
                    replies={item.replies}
                    people={context.people}
                    workspaceId={workspaceId}
                    issueId={issueId}
                    currentUserId={currentUserId}
                    canComment={canComment}
                    isAdmin={isAdmin}
                    threadTargets={threadTargets}
                  />
                </li>
              );
            })}
          </ol>
        )}

        {canComment && (
          <CommentComposer
            workspaceId={workspaceId}
            issueId={issueId}
            people={context.people}
            threadTargets={threadTargets}
            jumpShortcut
            quote={quote}
          />
        )}
      </section>
      <PrintEndnotes comments={comments.rows} />
    </>
  );
};

export default IssueTimeline;
