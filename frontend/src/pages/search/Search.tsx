/**
 * Search across the teams a person can see: issues, projects, initiatives,
 * documents and comments, grouped by kind. The contract does not mint a cursor
 * over an intersection of posting lists, so a kind tab reads more by asking for
 * a larger limit as its list end nears view, up to the route's cap, and past
 * that the page offers a narrower term instead of a next page.
 *
 * The term, team, kind and status filter live in the address, so a search can
 * be shared, survives a reload and comes back on the back button. Typing
 * replaces the entry rather than pushing one per keystroke, and the page holds
 * the term itself, so an address that lands late never undoes a keystroke.
 *
 * An exact issue key short circuits to that issue, since typing a key is the
 * most common search and the index is not the right answer for it.
 *
 * Escape in the term follows Linear: the first press clears a non-empty term
 * and keeps focus, and a press on an empty term leaves search for the page
 * before it, or the workspace home when search was the first page opened.
 *
 * Pressing Enter on a term, or opening one of its hits, remembers the search
 * with its filters. With the term focused and empty, those recent searches
 * are offered newest first: the arrow keys move through them and Enter runs
 * one again, filters and all.
 *
 * The hits move from the keyboard the way Linear's do: the arrow keys in the
 * term, or J and K with focus elsewhere, highlight one hit after another
 * across the kinds, and Enter opens the highlighted one. The highlight starts
 * over whenever the term, the tab or a filter changes.
 */

import type React from 'react';
import {
  useCallback,
  useDeferredValue,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
} from 'react';
import {
  LuClock,
  LuFileText,
  LuGoal,
  LuMessageSquare,
  LuSearch,
  LuX,
} from 'react-icons/lu';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { searchAll } from '../../api/views';
import ProjectStatusGlyph from '../../components/planning/ProjectStatusGlyph';
import { ErrorAlert } from '../../components/ui/alert';
import ListEndFoot from '../../components/ui/list-end-foot';
import Avatar from '../../components/ui/avatar';
import EmptyState from '../../components/ui/empty-state';
import Label from '../../components/ui/label';
import TextLink from '../../components/ui/link';
import { SelectField } from '../../components/ui/select';
import Spinner from '../../components/ui/spinner';
import { StatusIcon } from '../../components/ui/StatusIcon';
import WorkspaceShell from '../../components/workspace/WorkspaceShell';
import { useAuth } from '../../hooks/useAuth';
import { useHeldSearchParams } from '../../hooks/useHeldSearchParams';
import { useProjectStatuses } from '../../hooks/useProjectStatuses';
import { useShortcut } from '../../hooks/useShortcuts';
import { useWorkspace } from '../../hooks/useWorkspace';
import { useWorkspaceMembers } from '../../hooks/useWorkspaceMembers';
import { cn, Input } from '@webbpulse/ui';
import { m3ErrorMessage } from '../../lib/errors';
import { personLabel } from '../../lib/issuePeople';
import {
  documentPath,
  initiativePath,
  issuePath,
  projectPath,
  workspacePath,
} from '../../lib/paths';
import { INITIATIVE_STATUS_LABELS } from '../../lib/planningDisplay';
import {
  STATUS_CATEGORY_LABELS,
  STATUS_CATEGORY_ORDER,
} from '../../lib/propertyOptions';
import { searchKey } from '../../lib/queryKeys';
import {
  clearRecentSearches,
  forgetRecentSearch,
  readRecentSearches,
  recentSearchIdentity,
  recordRecentSearch,
  type RecentSearch,
} from '../../lib/recentSearches';
import {
  hasIndexableTerm,
  isIssueKey,
  isPartialIssueKey,
} from '../../lib/searchTerms';
import type { StatusLike } from '../../lib/statusAppearance';
import type {
  MemberRead,
  SearchCommentRead,
  SearchListRead,
  SearchResultRead,
  SearchType,
  StatusCategory,
} from '../../types/Api';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { useTeams } from '../../hooks/useTeams';
import { SearchReadSchema } from '../../api/schemas.generated';

/** How many hits of each kind the first read asks the route for. */
const RESULT_LIMIT = 50;

/** How many more hits a kind tab asks for each time its list end nears view. */
const GROW_BY = 50;

/** The most hits of one kind the route answers in one read. */
const SEARCH_MAX_LIMIT = 200;

/** One kind tab's longer read, held for the search it was made under. */
interface GrownKind {
  searchId: string;
  kind: SearchType;
  limit: number;
  rows: Required<SearchListRead>;
}

/** A kind tab's longer read in flight or failed, for the search it was made under. */
interface GrowState {
  searchId: string;
  kind: SearchType;
  pending: boolean;
  error: unknown;
}

/** How many hits of each kind the All tab lists before offering the kind's own tab. */
const PREVIEW_LIMIT = 5;

/** How often a search re-reads while its term is unchanged. */
const POLL_MS = 60000;

/** The tabs in the order they read, with the kind each narrows to. */
const TABS: { value: SearchType | ''; label: string }[] = [
  { value: '', label: 'All' },
  { value: 'issues', label: 'Issues' },
  { value: 'projects', label: 'Projects' },
  { value: 'initiatives', label: 'Initiatives' },
  { value: 'documents', label: 'Documents' },
  { value: 'comments', label: 'Comments' },
];

const KINDS = new Set<string>(TABS.map((tab) => tab.value));

const CATEGORIES = new Set<string>(STATUS_CATEGORY_ORDER);

const ROW =
  'flex h-row items-center border-b border-line px-4 transition-colors duration-100 hover:bg-surface has-[a:active]:bg-raised lg:px-6';

const COMMENT_ROW =
  'flex items-start border-b border-line px-4 py-2 transition-colors duration-100 hover:bg-surface has-[a:active]:bg-raised lg:px-6';

const ROW_LINK = 'flex min-w-0 flex-1 items-center gap-2.5 rounded-xs';

/** The status a hit carries, in the shape the glyph resolves. */
const statusOf = (hit: SearchResultRead): StatusLike | undefined =>
  hit.status_category === null || hit.status_category === undefined
    ? undefined
    : {
        id: hit.status_id,
        category: hit.status_category,
        color: hit.status_color ?? null,
        icon: hit.status_icon ?? null,
      };

/** The kinds in the order the page lists them. */
const KIND_ORDER: SearchType[] = [
  'issues',
  'projects',
  'initiatives',
  'documents',
  'comments',
];

/** The address a comment hit opens: its document or issue, scrolled to it. */
const commentHitPath = (
  slug: string,
  comment: Pick<SearchCommentRead, 'comment_id' | 'document_id' | 'issue_key'>
): string =>
  `${
    comment.document_id
      ? documentPath(slug, comment.document_id)
      : issuePath(slug, comment.issue_key)
  }#comment-${comment.comment_id}`;

/** One kind's heading, with a way into its own tab when the All tab cut it short. */
const SectionHeading: React.FC<{
  id: string;
  label: string;
  total: number;
  onShowAll: (() => void) | null;
}> = ({ id, label, total, onShowAll }) => (
  <div className="flex items-center justify-between border-b border-line px-4 py-1.5 lg:px-6">
    <h2 id={id} className="text-xs font-medium text-text-muted">
      {label}
      <span className="ml-1.5 text-text-faint tabular-nums">{total}</span>
    </h2>
    {onShowAll !== null && (
      <button
        type="button"
        onClick={onShowAll}
        className="rounded-xs text-xs text-text-faint hover:text-text focus-visible:ring-1 focus-visible:ring-accent focus-visible:outline-none"
      >
        Show all {label.toLowerCase()}
      </button>
    )}
  </div>
);

/** The filters a recent search ran under, in words, or nothing when it had none. */
const recentFilterSummary = (
  entry: RecentSearch,
  teamNames: Map<string, string>
): string =>
  [
    entry.team === '' ? '' : (teamNames.get(entry.team) ?? ''),
    entry.type === ''
      ? ''
      : (TABS.find((option) => option.value === entry.type)?.label ?? ''),
    CATEGORIES.has(entry.status)
      ? STATUS_CATEGORY_LABELS[entry.status as StatusCategory]
      : '',
  ]
    .filter((part) => part !== '')
    .join(' · ');

/** Searches issues, projects, initiatives, documents and comments across the visible teams. */
export const Search: React.FC = () => {
  const { workspace } = useWorkspace();
  const { statusOf: projectStatusOf } = useProjectStatuses();
  const navigate = useNavigate();
  const location = useLocation();
  const auth = useQueryAuth();
  const [params, setParams] = useHeldSearchParams();

  const term = params.get('q') ?? '';
  const teamId = params.get('team') ?? '';
  const rawType = params.get('type') ?? '';
  const tab = (KINDS.has(rawType) ? rawType : '') as SearchType | '';
  const rawStatus = params.get('status') ?? '';
  const statusCategory = (CATEGORIES.has(rawStatus) ? rawStatus : '') as
    StatusCategory | '';

  const workspaceId = workspace?.id ?? '';
  const viewerId = useAuth().user?.id ?? '';
  const slug = workspace?.slug ?? '';

  const recentListId = useId();
  const [recentState, setRecentState] = useState(() => ({
    workspaceId,
    viewerId,
    rows: readRecentSearches(workspaceId, viewerId),
  }));
  if (
    recentState.workspaceId !== workspaceId ||
    recentState.viewerId !== viewerId
  ) {
    setRecentState({
      workspaceId,
      viewerId,
      rows: readRecentSearches(workspaceId, viewerId),
    });
  }
  const recent = recentState.rows;
  const [termFocused, setTermFocused] = useState(false);
  const [highlight, setHighlight] = useState(-1);
  const showsRecent = termFocused && term === '' && recent.length > 0;
  const active = showsRecent && highlight < recent.length ? highlight : -1;

  /** Replaces the list on screen with the one storage now holds. */
  const showRecent = useCallback(
    (rows: RecentSearch[]) => {
      setRecentState({ workspaceId, viewerId, rows });
    },
    [workspaceId, viewerId]
  );

  /** Remembers the search on screen, when its term is one the index can run. */
  const rememberSearch = useCallback(() => {
    const trimmed = term.trim();
    if (
      trimmed === '' ||
      !hasIndexableTerm(trimmed) ||
      isIssueKey(trimmed) ||
      isPartialIssueKey(trimmed)
    ) {
      return;
    }
    showRecent(
      recordRecentSearch(workspaceId, viewerId, {
        q: trimmed,
        team: teamId,
        type: tab,
        status: statusCategory,
      })
    );
  }, [term, workspaceId, viewerId, teamId, tab, statusCategory, showRecent]);

  /** Runs a recent search again, putting its term and filters in the address. */
  const rerunSearch = useCallback(
    (entry: RecentSearch) => {
      const next = new URLSearchParams();
      next.set('q', entry.q);
      if (entry.team !== '') next.set('team', entry.team);
      if (entry.type !== '') next.set('type', entry.type);
      if (entry.status !== '') next.set('status', entry.status);
      setParams(next, { replace: false });
      setHighlight(-1);
      showRecent(recordRecentSearch(workspaceId, viewerId, entry));
    },
    [setParams, showRecent, workspaceId, viewerId]
  );

  const setParam = useCallback(
    (name: string, value: string, replace: boolean) => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          if (value === '') next.delete(name);
          else next.set(name, value);
          return next;
        },
        { replace }
      );
    },
    [setParams]
  );

  const deferred = useDeferredValue(term).trim();
  const isKey = isIssueKey(deferred);
  const isPartialKey = isPartialIssueKey(deferred);
  const indexable = hasIndexableTerm(deferred);
  const enabled =
    workspaceId !== '' &&
    deferred !== '' &&
    indexable &&
    !isKey &&
    !isPartialKey;

  const { data: teams } = useTeams();
  const members = useWorkspaceMembers(workspaceId, enabled);

  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) =>
      searchAll(
        workspaceId,
        deferred,
        {
          ...(teamId === '' ? {} : { team_id: teamId }),
          ...(statusCategory === '' ? {} : { status_category: statusCategory }),
          limit: RESULT_LIMIT,
        },
        signal
      ),
    {
      parse: SearchReadSchema,
      intervalMs: POLL_MS,
      enabled,
      queryKey: searchKey(workspaceId, deferred, teamId, '', statusCategory),
      auth,
    }
  );

  const teamNames = useMemo(
    () => new Map((teams ?? []).map((team) => [team.id, team.name])),
    [teams]
  );
  const people = useMemo(
    () => new Map<string, MemberRead>(members.map((m) => [m.user_id, m])),
    [members]
  );

  const goToKey = useCallback(() => {
    if (!isKey) return;
    void navigate(issuePath(slug, deferred.toUpperCase()));
  }, [isKey, navigate, slug, deferred]);

  const searchId = JSON.stringify([
    workspaceId,
    deferred,
    teamId,
    statusCategory,
  ]);
  const searchIdRef = useRef(searchId);
  useEffect(() => {
    searchIdRef.current = searchId;
  }, [searchId]);
  const [grownKind, setGrownKind] = useState<GrownKind | null>(null);
  const [growState, setGrowState] = useState<GrowState | null>(null);
  const grown =
    grownKind !== null && grownKind.searchId === searchId ? grownKind : null;
  const growing =
    growState !== null &&
    growState.searchId === searchId &&
    growState.kind === tab
      ? growState
      : null;

  /** The hits of one kind, from the longer read when that kind has one. */
  const rowsOf = <K extends keyof Required<SearchListRead>>(
    kind: SearchType,
    field: K
  ): Required<SearchListRead>[K] | [] =>
    grown !== null && grown.kind === kind
      ? grown.rows[field]
      : (data?.[field] ?? []);

  const results = rowsOf('issues', 'results');
  const projects = rowsOf('projects', 'projects');
  const initiatives = rowsOf('initiatives', 'initiatives');
  const documents = rowsOf('documents', 'documents');
  const comments = rowsOf('comments', 'comments');

  const counts: Record<SearchType, number> = {
    issues: results.length,
    projects: projects.length,
    initiatives: initiatives.length,
    documents: documents.length,
    comments: comments.length,
  };
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0);

  /** How many hits of a kind the read it is drawn from asked for. */
  const limitOf = (kind: SearchType): number =>
    grown !== null && grown.kind === kind ? grown.limit : RESULT_LIMIT;

  const tabHasMore =
    tab !== '' &&
    counts[tab] >= limitOf(tab) &&
    limitOf(tab) < SEARCH_MAX_LIMIT;

  /** Asks the route for more of the open kind, replacing its rows once they land. */
  const growTab = (): void => {
    if (tab === '' || !tabHasMore || growing?.pending === true) return;
    const kind = tab;
    const limit = Math.min(limitOf(kind) + GROW_BY, SEARCH_MAX_LIMIT);
    const startedOn = searchId;
    setGrowState({ searchId: startedOn, kind, pending: true, error: null });
    searchAll(workspaceId, deferred, {
      ...(teamId === '' ? {} : { team_id: teamId }),
      ...(statusCategory === '' ? {} : { status_category: statusCategory }),
      type: kind,
      limit,
    }).then(
      (rows) => {
        if (searchIdRef.current !== startedOn) return;
        setGrownKind({ searchId: startedOn, kind, limit, rows });
        setGrowState(null);
      },
      (failure: unknown) => {
        if (searchIdRef.current !== startedOn) return;
        setGrowState({
          searchId: startedOn,
          kind,
          pending: false,
          error: failure,
        });
      }
    );
  };

  /** Whether a kind is listed under the current tab. */
  const shows = (kind: SearchType): boolean =>
    (tab === '' || tab === kind) && counts[kind] > 0;

  /** The hits of one kind the current tab lists. */
  const visible = <T,>(rows: T[]): T[] =>
    tab === '' ? rows.slice(0, PREVIEW_LIMIT) : rows;

  const emptyTab = tab !== '' && counts[tab] === 0;
  const listsHits =
    !isKey &&
    deferred !== '' &&
    indexable &&
    !isLoading &&
    total > 0 &&
    !emptyTab;

  const pathsByKind: Record<SearchType, string[]> = {
    issues: visible(results).map((result) => issuePath(slug, result.key)),
    projects: visible(projects).map((project) => projectPath(slug, project)),
    initiatives: visible(initiatives).map((initiative) =>
      initiativePath(slug, initiative)
    ),
    documents: visible(documents).map((row) =>
      documentPath(slug, row.document_id)
    ),
    comments: visible(comments).map((comment) => commentHitPath(slug, comment)),
  };
  const hitPaths = listsHits
    ? KIND_ORDER.filter((kind) => shows(kind)).flatMap(
        (kind) => pathsByKind[kind]
      )
    : [];
  const offsets = {} as Record<SearchType, number>;
  KIND_ORDER.filter((kind) => shows(kind)).reduce((start, kind) => {
    offsets[kind] = start;
    return start + pathsByKind[kind].length;
  }, 0);

  const hitListId = useId();
  const resultsScope = [deferred, tab, teamId, statusCategory].join('\u0000');
  const [cursorState, setCursorState] = useState({
    scope: resultsScope,
    index: -1,
  });
  const cursor =
    cursorState.scope === resultsScope && cursorState.index < hitPaths.length
      ? cursorState.index
      : -1;
  const hitCount = hitPaths.length;
  const cursorPath = cursor >= 0 ? (hitPaths[cursor] ?? null) : null;

  /** Moves the highlight one hit down or up, stopping at either end. */
  const moveCursor = useCallback(
    (step: 1 | -1) => {
      if (hitCount === 0) return;
      const start = step > 0 ? 0 : hitCount - 1;
      const next =
        cursor < 0 ? start : Math.min(hitCount - 1, Math.max(0, cursor + step));
      setCursorState({ scope: resultsScope, index: next });
    },
    [cursor, hitCount, resultsScope]
  );

  /** Opens the highlighted hit, remembering the search first. */
  const openCursor = useCallback(() => {
    if (cursorPath === null) return;
    rememberSearch();
    void navigate(cursorPath);
  }, [cursorPath, rememberSearch, navigate]);

  useEffect(() => {
    if (cursor < 0) return;
    document
      .getElementById(`${hitListId}-${cursor}`)
      ?.scrollIntoView?.({ block: 'nearest' });
  }, [cursor, hitListId]);

  useShortcut({
    keys: 'j',
    label: 'Next result',
    group: 'Search',
    enabled: hitCount > 0,
    handler: () => {
      moveCursor(1);
    },
  });
  useShortcut({
    keys: 'k',
    label: 'Previous result',
    group: 'Search',
    enabled: hitCount > 0,
    handler: () => {
      moveCursor(-1);
    },
  });
  useShortcut({
    keys: 'arrowdown',
    label: 'Next result',
    group: 'Search',
    enabled: hitCount > 0,
    handler: () => {
      moveCursor(1);
    },
  });
  useShortcut({
    keys: 'arrowup',
    label: 'Previous result',
    group: 'Search',
    enabled: hitCount > 0,
    handler: () => {
      moveCursor(-1);
    },
  });
  useShortcut({
    keys: 'enter',
    label: 'Open result',
    group: 'Search',
    enabled: cursorPath !== null,
    handler: () => {
      openCursor();
    },
  });

  /** The props that mark one hit's link as the highlighted one. */
  const hitProps = (kind: SearchType, index: number) => {
    const position = offsets[kind] + index;
    const highlighted = position === cursor;
    return {
      id: `${hitListId}-${position}`,
      ...(highlighted
        ? { 'aria-current': true as const, 'data-highlighted': 'true' }
        : {}),
    };
  };

  /** The row class, lit while its hit is highlighted. */
  const rowClass = (kind: SearchType, index: number, base = ROW): string =>
    cn(base, offsets[kind] + index === cursor && 'bg-surface');

  /**
   * Moves through the hits or the recent searches, opens the highlighted one,
   * clears a
   * non-empty term on Escape, or leaves search when the term is already empty.
   */
  const onTermKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLInputElement>) => {
      if (event.nativeEvent.isComposing) return;
      if (showsRecent && event.key === 'ArrowDown') {
        event.preventDefault();
        setHighlight(active + 1 >= recent.length ? 0 : active + 1);
        return;
      }
      if (showsRecent && event.key === 'ArrowUp') {
        event.preventDefault();
        setHighlight(active <= 0 ? recent.length - 1 : active - 1);
        return;
      }
      if (showsRecent && event.key === 'Enter' && active >= 0) {
        event.preventDefault();
        const entry = recent[active];
        if (entry !== undefined) rerunSearch(entry);
        return;
      }
      if (!showsRecent && hitCount > 0 && event.key === 'ArrowDown') {
        event.preventDefault();
        moveCursor(1);
        return;
      }
      if (!showsRecent && hitCount > 0 && event.key === 'ArrowUp') {
        event.preventDefault();
        moveCursor(-1);
        return;
      }
      if (!showsRecent && cursorPath !== null && event.key === 'Enter') {
        event.preventDefault();
        openCursor();
        return;
      }
      if (event.key !== 'Escape') return;
      event.preventDefault();
      event.stopPropagation();
      if (term !== '') {
        setParam('q', '', true);
        return;
      }
      event.currentTarget.blur();
      if (location.key === 'default') {
        void navigate(workspacePath(slug), { replace: true });
      } else {
        void navigate(-1);
      }
    },
    [
      showsRecent,
      active,
      recent,
      rerunSearch,
      hitCount,
      moveCursor,
      cursorPath,
      openCursor,
      term,
      setParam,
      location.key,
      navigate,
      slug,
    ]
  );

  /** The heading for one kind, offering its tab when the All tab cut it short. */
  const heading = (kind: SearchType, label: string) => (
    <SectionHeading
      id={`search-${kind}`}
      label={label}
      total={counts[kind]}
      onShowAll={
        tab === '' && counts[kind] > PREVIEW_LIMIT
          ? () => {
              setParam('type', kind, false);
            }
          : null
      }
    />
  );

  const showsIssueFilter = tab === '' || tab === 'issues';
  const capped = (Object.keys(counts) as SearchType[]).some(
    (kind) =>
      shows(kind) &&
      counts[kind] >= limitOf(kind) &&
      (tab === '' || limitOf(kind) >= SEARCH_MAX_LIMIT)
  );
  const capLimit = tab === '' ? RESULT_LIMIT : limitOf(tab);
  const tabLabel = TABS.find((option) => option.value === tab)?.label ?? '';

  return (
    <WorkspaceShell
      title="Search"
      toolbar={
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            rememberSearch();
            goToKey();
          }}
        >
          <div
            className="relative w-72"
            onFocus={() => {
              setTermFocused(true);
            }}
            onBlur={(event) => {
              if (
                event.relatedTarget instanceof Node &&
                event.currentTarget.contains(event.relatedTarget)
              ) {
                return;
              }
              setTermFocused(false);
              setHighlight(-1);
            }}
          >
            <Label htmlFor="search-term" hidden>
              Search
            </Label>
            <LuSearch
              aria-hidden="true"
              className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-text-faint"
            />
            <Input
              id="search-term"
              type="search"
              className="pl-8"
              placeholder="Search issues, projects, documents and comments"
              autoComplete="off"
              value={term}
              autoFocus
              {...(showsRecent ? { 'aria-controls': recentListId } : {})}
              {...(active >= 0
                ? { 'aria-activedescendant': `${recentListId}-${active}` }
                : {})}
              onChange={(event) => {
                setParam('q', event.target.value, true);
                setHighlight(-1);
              }}
              onKeyDown={onTermKeyDown}
            />
            {showsRecent && (
              <div className="absolute top-full left-0 z-20 mt-1 w-[28rem] max-w-[calc(100vw-2rem)] overflow-hidden rounded-md border border-line bg-overlay py-1 shadow-overlay">
                <div className="flex items-center justify-between px-2 py-1">
                  <span className="text-xs font-medium text-text-faint">
                    Recent
                  </span>
                  <button
                    type="button"
                    onMouseDown={(event) => {
                      event.preventDefault();
                    }}
                    onClick={() => {
                      clearRecentSearches(workspaceId, viewerId);
                      showRecent([]);
                      setHighlight(-1);
                    }}
                    className="rounded-xs text-xs text-text-faint hover:text-text focus-visible:ring-1 focus-visible:ring-accent focus-visible:outline-none"
                  >
                    Clear recent
                  </button>
                </div>
                <ul
                  id={recentListId}
                  role="listbox"
                  aria-label="Recent searches"
                >
                  {recent.map((entry, index) => {
                    const summary = recentFilterSummary(entry, teamNames);
                    return (
                      <li
                        key={recentSearchIdentity(entry)}
                        id={`${recentListId}-${index}`}
                        role="option"
                        aria-selected={index === active}
                        className={cn(
                          'flex cursor-pointer items-center gap-2 px-2 py-1.5 text-sm hover:bg-raised hover:text-text',
                          index === active
                            ? 'bg-raised text-text'
                            : 'text-text-muted'
                        )}
                        onMouseDown={(event) => {
                          event.preventDefault();
                        }}
                        onClick={() => {
                          rerunSearch(entry);
                        }}
                        onMouseEnter={() => {
                          setHighlight(index);
                        }}
                      >
                        <LuClock
                          aria-hidden="true"
                          className="h-3.5 w-3.5 shrink-0 text-text-faint"
                        />
                        <span className="min-w-0 flex-1 truncate">
                          {entry.q}
                        </span>
                        {summary !== '' && (
                          <span className="shrink-0 truncate text-xs text-text-faint">
                            {summary}
                          </span>
                        )}
                        <button
                          type="button"
                          aria-label={`Remove ${entry.q} from recent searches`}
                          onMouseDown={(event) => {
                            event.preventDefault();
                          }}
                          onClick={(event) => {
                            event.stopPropagation();
                            showRecent(
                              forgetRecentSearch(workspaceId, viewerId, entry)
                            );
                            setHighlight(-1);
                          }}
                          className="shrink-0 rounded-xs p-0.5 text-text-faint hover:text-text focus-visible:ring-1 focus-visible:ring-accent focus-visible:outline-none"
                        >
                          <LuX aria-hidden="true" className="h-3 w-3" />
                        </button>
                      </li>
                    );
                  })}
                </ul>
              </div>
            )}
          </div>
          <SelectField
            id="search-team"
            label="Team"
            hideLabel
            className="w-44"
            value={teamId}
            onChange={(event) => {
              setParam('team', event.target.value, false);
            }}
          >
            <option value="">Every team</option>
            {(teams ?? []).map((team) => (
              <option key={team.id} value={team.id}>
                {team.name}
              </option>
            ))}
          </SelectField>
          {showsIssueFilter && (
            <SelectField
              id="search-status"
              label="Status"
              hideLabel
              className="w-40"
              value={statusCategory}
              onChange={(event) => {
                setParam('status', event.target.value, false);
              }}
            >
              <option value="">Any status</option>
              {STATUS_CATEGORY_ORDER.map((category) => (
                <option key={category} value={category}>
                  {STATUS_CATEGORY_LABELS[category]}
                </option>
              ))}
            </SelectField>
          )}
        </form>
      }
      flush
    >
      <div
        role="tablist"
        aria-label="Result type"
        className="flex flex-wrap gap-1 border-b border-line px-4 py-1.5 lg:px-6"
      >
        {TABS.map((option) => {
          const selected = tab === option.value;
          const count = option.value === '' ? total : counts[option.value];
          return (
            <button
              key={option.value || 'all'}
              type="button"
              role="tab"
              aria-selected={selected}
              onClick={() => {
                setParam('type', option.value, false);
              }}
              className={cn(
                'rounded-md px-2 py-1 text-sm transition-colors duration-100 focus-visible:ring-1 focus-visible:ring-accent focus-visible:outline-none',
                selected
                  ? 'bg-raised text-text'
                  : 'text-text-muted hover:text-text'
              )}
            >
              {option.label}
              {data !== undefined && enabled && (
                <span className="ml-1.5 text-xs text-text-faint tabular-nums">
                  {count}
                </span>
              )}
            </button>
          );
        })}
      </div>
      <div
        className="min-h-0 flex-1 overflow-y-auto"
        onClickCapture={(event) => {
          if (
            event.target instanceof Element &&
            event.target.closest('a[href]') !== null
          ) {
            rememberSearch();
          }
        }}
      >
        {error !== null && (
          <div className="px-4 pt-3 lg:px-6">
            <ErrorAlert
              message={m3ErrorMessage(error, 'Could not run that search.')}
            />
          </div>
        )}

        {isKey ? (
          <p className="px-4 py-3 text-sm text-text-muted lg:px-6">
            <TextLink to={issuePath(slug, deferred.toUpperCase())}>
              Go to {deferred.toUpperCase()}
            </TextLink>
          </p>
        ) : deferred === '' ? (
          <EmptyState
            icon={<LuSearch />}
            message="Type a word to search the teams you can see."
          />
        ) : !indexable ? (
          <EmptyState message="Keep typing to search." />
        ) : isLoading ? (
          <Spinner label="Searching" />
        ) : total === 0 ? (
          <EmptyState message="Nothing matched that search." />
        ) : emptyTab ? (
          <EmptyState
            message={`No ${TABS.find((option) => option.value === tab)?.label.toLowerCase() ?? 'results'} matched that search.`}
          />
        ) : (
          <>
            {shows('issues') && (
              <section aria-labelledby="search-issues">
                {heading('issues', 'Issues')}
                <ul>
                  {visible(results).map((result, index) => {
                    const assignee =
                      result.assignee_id === null
                        ? undefined
                        : people.get(result.assignee_id);
                    return (
                      <li
                        key={result.issue_id}
                        className={rowClass('issues', index)}
                      >
                        <Link
                          to={issuePath(slug, result.key)}
                          {...hitProps('issues', index)}
                          data-hover="parent"
                          className={ROW_LINK}
                        >
                          <StatusIcon
                            status={statusOf(result)}
                            {...(result.status_name === null ||
                            result.status_name === undefined
                              ? {}
                              : { name: result.status_name })}
                          />
                          <span className="w-16 shrink-0 truncate font-mono text-xs text-text-faint">
                            {result.key}
                          </span>
                          <span className="min-w-0 flex-1 truncate text-sm font-medium text-text">
                            {result.title}
                          </span>
                          <span className="hidden shrink-0 truncate text-xs text-text-faint sm:inline">
                            {teamNames.get(result.team_id) ?? ''}
                          </span>
                          {result.assignee_id === null ? (
                            <span
                              aria-label="Unassigned"
                              role="img"
                              className="h-4 w-4 shrink-0 rounded-full border border-dashed border-line-strong"
                            />
                          ) : (
                            <span
                              role="img"
                              aria-label={`Assigned to ${personLabel(assignee)}`}
                              title={personLabel(assignee)}
                              className="shrink-0"
                            >
                              <Avatar
                                name={personLabel(assignee)}
                                src={assignee?.avatar_url ?? null}
                                size="xs"
                              />
                            </span>
                          )}
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              </section>
            )}
            {shows('projects') && (
              <section aria-labelledby="search-projects">
                {heading('projects', 'Projects')}
                <ul>
                  {visible(projects).map((project, index) => (
                    <li
                      key={project.project_id}
                      className={rowClass('projects', index)}
                    >
                      <Link
                        to={projectPath(slug, project)}
                        {...hitProps('projects', index)}
                        data-hover="parent"
                        className={ROW_LINK}
                      >
                        <ProjectStatusGlyph
                          status={project.status}
                          name={projectStatusOf(project).name}
                          color={projectStatusOf(project).color}
                        />
                        <span className="min-w-0 flex-1 truncate text-sm font-medium text-text">
                          {project.name}
                        </span>
                        <span className="hidden shrink-0 truncate text-xs text-text-faint sm:inline">
                          {project.team_ids
                            .map((id) => teamNames.get(id))
                            .filter((name) => name !== undefined)
                            .join(', ')}
                        </span>
                        <span className="w-20 shrink-0 truncate text-right text-xs text-text-faint">
                          {projectStatusOf(project).name}
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {shows('initiatives') && (
              <section aria-labelledby="search-initiatives">
                {heading('initiatives', 'Initiatives')}
                <ul>
                  {visible(initiatives).map((initiative, index) => (
                    <li
                      key={initiative.initiative_id}
                      className={rowClass('initiatives', index)}
                    >
                      <Link
                        to={initiativePath(slug, initiative)}
                        {...hitProps('initiatives', index)}
                        data-hover="parent"
                        className={ROW_LINK}
                      >
                        <LuGoal
                          aria-hidden="true"
                          className="h-3.5 w-3.5 shrink-0 text-text-faint"
                        />
                        <span className="min-w-0 flex-1 truncate text-sm font-medium text-text">
                          {initiative.name}
                        </span>
                        <span className="w-20 shrink-0 truncate text-right text-xs text-text-faint">
                          {INITIATIVE_STATUS_LABELS[initiative.status]}
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {shows('documents') && (
              <section aria-labelledby="search-documents">
                {heading('documents', 'Documents')}
                <ul>
                  {visible(documents).map((row, index) => (
                    <li
                      key={row.document_id}
                      className={rowClass('documents', index)}
                    >
                      <Link
                        to={documentPath(slug, row.document_id)}
                        {...hitProps('documents', index)}
                        data-hover="parent"
                        className={ROW_LINK}
                      >
                        <LuFileText
                          aria-hidden="true"
                          className="h-3.5 w-3.5 shrink-0 text-text-faint"
                        />
                        <span className="truncate text-sm font-medium text-text">
                          {row.title}
                        </span>
                        <span className="shrink-0 truncate text-xs text-text-faint">
                          {row.parent_name}
                        </span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {shows('comments') && (
              <section aria-labelledby="search-comments">
                {heading('comments', 'Comments')}
                <ul>
                  {visible(comments).map((comment, index) => {
                    const author = people.get(comment.author_id);
                    return (
                      <li
                        key={comment.comment_id}
                        className={rowClass('comments', index, COMMENT_ROW)}
                      >
                        <Link
                          to={commentHitPath(slug, comment)}
                          {...hitProps('comments', index)}
                          data-hover="parent"
                          className="flex min-w-0 flex-1 items-start gap-2.5 rounded-xs"
                        >
                          <LuMessageSquare
                            aria-hidden="true"
                            className="mt-0.5 h-3.5 w-3.5 shrink-0 text-text-faint"
                          />
                          <span className="min-w-0 flex-1">
                            <span className="flex items-center gap-2">
                              <span className="w-16 shrink-0 truncate font-mono text-xs text-text-faint">
                                {comment.document_id
                                  ? 'Doc'
                                  : comment.issue_key}
                              </span>
                              <span className="truncate text-sm font-medium text-text">
                                {comment.document_id
                                  ? (comment.document_title ?? 'Document')
                                  : comment.issue_title}
                              </span>
                            </span>
                            <span className="mt-0.5 line-clamp-2 text-xs text-text-muted">
                              {comment.snippet}
                            </span>
                          </span>
                          <span
                            role="img"
                            aria-label={`Comment by ${personLabel(author)}`}
                            title={personLabel(author)}
                            className="shrink-0"
                          >
                            <Avatar
                              name={personLabel(author)}
                              src={author?.avatar_url ?? null}
                              size="xs"
                            />
                          </span>
                        </Link>
                      </li>
                    );
                  })}
                </ul>
              </section>
            )}
            {tab !== '' && counts[tab] > 0 && (
              <ListEndFoot
                hasMore={tabHasMore}
                isFetching={growing?.pending === true}
                error={growing?.error ?? null}
                onLoadMore={growTab}
                loadedCount={counts[tab]}
                noun={tabLabel.toLowerCase()}
              />
            )}
            {capped && (
              <p className="px-4 py-3 text-xs text-text-faint lg:px-6">
                Showing the first {capLimit} matches of each kind. Narrow the
                term to see fewer, more exact ones.
              </p>
            )}
          </>
        )}
      </div>
    </WorkspaceShell>
  );
};

export default Search;
