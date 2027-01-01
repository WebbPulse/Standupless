/**
 * The anonymous share reader.
 *
 * The route sits outside `ProtectedRoute` and outside `WorkspaceProvider`,
 * because a reader holding a token has neither a session nor a workspace to
 * resolve a slug against. The three reads it makes carry no credential at all,
 * so the page renders identically for a signed-in reader and a signed-out one:
 * if the answer varied with who was asking, a share link would become a way to
 * probe membership.
 *
 * The target is read first, because the token is what decides whether the
 * second read is the one issue or the view listing. A token that does not
 * resolve, has expired or was revoked answers the same 404 in all three cases,
 * so the page says only that the link does not work and offers no way to find
 * out more.
 *
 * The token arrives in the fragment, or in the path of an older link, and the
 * page takes it out of the address before it reads anything.
 */

import type React from 'react';
import { useCallback, useEffect, useState } from 'react';
import { usePolledQuery } from '@webbpulse/api-client/react';
import {
  getSharedIssue,
  getSharedTarget,
  listSharedViewIssues,
} from '../../api/access';
import {
  SharedIssueSchema,
  SharedTargetSchema,
  SharedViewPageSchema,
} from '../../api/schemas.generated';
import { Wordmark } from '../../brand';
import { LabelChip } from '../../components/ui/badge';
import Button from '../../components/ui/button';
import Markdown from '../../components/ui/markdown';
import Spinner from '../../components/ui/spinner';
import { StatusIcon } from '../../components/ui/StatusIcon';
import { isStatusCategory } from '../../lib/statusAppearance';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import { dateLabel } from '../../lib/accessDisplay';
import { MediaContext } from '../../lib/mediaContext';
import { LOOKUP_POLL_MS } from '../../lib/polling';
import {
  sharedIssueKey,
  sharedTargetKey,
  sharedViewKey,
} from '../../lib/queryKeys';
import {
  addressShareToken,
  heldShareToken,
  SHARED_PATH,
  type ShareTokenState,
} from '../../lib/shareToken';
import type {
  SharedIssueRead,
  SharedIssueSummaryRead,
  SharedStatusRead,
} from '../../types/Api';

/** How many rows one page of a shared view asks for. */
const PAGE_SIZE = 50;

/** What the page is doing, once the first read has settled. */
type LoadState = 'loading' | 'ready' | 'missing';

/** The rows and cursor the Load more button has added past the first page. */
interface LaterPages {
  issues: SharedIssueSummaryRead[];
  cursor: string | null;
  paged: boolean;
}

const NO_LATER_PAGES: LaterPages = { issues: [], cursor: null, paged: false };

/**
 * Appends rows to a listing, skipping any whose key it already holds.
 *
 * @param held - The rows already shown.
 * @param added - The rows a later read brought back.
 * @returns The held rows followed by the new ones.
 */
const mergeRows = (
  held: SharedIssueSummaryRead[],
  added: SharedIssueSummaryRead[]
): SharedIssueSummaryRead[] => {
  if (added.length === 0) return held;
  const seen = new Set(held.map((row) => row.issue_key));
  return [...held, ...added.filter((row) => !seen.has(row.issue_key))];
};

/** The part of a query's result the load state is told from. */
interface Settled {
  data: unknown;
  error: unknown;
}

/**
 * Tells the page's state from the target read and the read that follows it,
 * which is the issue for a shared issue and the first page for a shared view.
 * Any refusal reads as missing, so the page never says why.
 *
 * @param target - The share target read.
 * @param body - The follow-up read.
 * @returns Whether the page is loading, ready or missing.
 */
const loadState = (target: Settled, body: Settled): LoadState => {
  if (target.data === null)
    return target.error === null ? 'loading' : 'missing';
  if (body.data !== null) return 'ready';
  return body.error === null ? 'loading' : 'missing';
};

/** The chrome around every shared page: a wordmark bar and a centred column. */
const Frame: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="min-h-screen bg-bg text-text">
    <meta name="referrer" content="no-referrer" />
    <header className="flex h-topbar items-center border-b border-line px-4 lg:px-6">
      <Wordmark size={18} />
    </header>
    <main className="mx-auto max-w-3xl space-y-8 px-4 py-8 lg:px-6">
      {children}
    </main>
  </div>
);

/** What the page shows until the link has opened. */
const Opening: React.FC = () => (
  <Frame>
    <Spinner label="Opening this share link" />
  </Frame>
);

/** Renders one status as the chip both the issue and the listing use. */
const StatusChip: React.FC<{ status: SharedStatusRead }> = ({ status }) => (
  <span className="inline-flex h-5 items-center gap-1.5 rounded-full border border-line px-1.5 text-2xs whitespace-nowrap text-text-muted">
    <StatusIcon
      status={{
        category: isStatusCategory(status.category)
          ? status.category
          : 'backlog',
        color: status.color ?? null,
        icon: status.icon ?? null,
      }}
      className="h-3 w-3"
    />
    {status.name}
  </span>
);

/** The state a token that does not resolve lands in, with no detail in it. */
const NotShared: React.FC = () => (
  <div className="space-y-2">
    <h1 className="text-xl font-semibold">Link not found</h1>
    <p className="text-sm text-text-muted">
      This share link does not work. It may have been revoked or it may have
      expired. Ask whoever sent it to you for a new one.
    </p>
  </div>
);

/**
 * Renders the one issue a token resolves to, with its comments. The images and
 * videos the text embeds open through the tokens the share read handed out,
 * each bound to this one issue.
 */
const SharedIssuePanel: React.FC<{ issue: SharedIssueRead }> = ({ issue }) => (
  <MediaContext.Provider
    value={{
      tokens: issue.media ?? {},
      refresh: () => undefined,
      blockedUntil: issue.downloads_blocked_until ?? null,
    }}
  >
    <article className="space-y-6">
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-xs text-text-faint">
            {issue.issue_key}
          </span>
          {issue.status && <StatusChip status={issue.status} />}
          {issue.labels.map((label) => (
            <LabelChip key={label.name} color={label.color} name={label.name} />
          ))}
        </div>
        <h2 className="text-xl font-semibold">{issue.title}</h2>
        <p className="text-xs text-text-muted">
          {issue.assignee_name === null
            ? 'Unassigned'
            : `Assigned to ${issue.assignee_name}`}
          , updated {dateLabel(issue.updated_at)}
          {issue.due_date === null ? '' : `, due ${dateLabel(issue.due_date)}`}
        </p>
      </header>

      {issue.body !== null && issue.body !== '' && (
        <Markdown source={issue.body} />
      )}

      <section className="space-y-3 border-t border-line pt-6">
        <h3 className="text-base font-semibold">Comments</h3>
        {issue.comments.length === 0 ? (
          <p className="text-sm text-text-muted">There are no comments.</p>
        ) : (
          <ul className="divide-y divide-line">
            {issue.comments.map((comment, index) => (
              <li
                key={`${comment.author_name}-${comment.created_at}-${String(index)}`}
                className="space-y-1 py-3"
              >
                <p className="text-xs text-text-muted">
                  <span className="font-medium text-text">
                    {comment.author_name}
                  </span>
                  , {dateLabel(comment.created_at)}
                </p>
                <Markdown source={comment.body} density="compact" />
              </li>
            ))}
          </ul>
        )}
      </section>
    </article>
  </MediaContext.Provider>
);

/** Renders the issues a shared view selects, a page at a time. */
const SharedViewPanel: React.FC<{
  issues: SharedIssueSummaryRead[];
  hasMore: boolean;
  isPaging: boolean;
  onLoadMore: () => void;
}> = ({ issues, hasMore, isPaging, onLoadMore }) => (
  <section className="space-y-4">
    {issues.length === 0 ? (
      <p className="text-sm text-text-muted">
        This view has no issues in it right now.
      </p>
    ) : (
      <ul className="rounded-md border border-line">
        {issues.map((issue) => (
          <li
            key={issue.issue_key}
            className="flex h-row items-center gap-2.5 border-b border-line px-3 transition-colors duration-100 last:border-b-0 hover:bg-surface"
          >
            <span className="shrink-0 font-mono text-xs text-text-faint">
              {issue.issue_key}
            </span>
            <span className="min-w-0 flex-1 truncate text-sm text-text">
              {issue.title}
            </span>
            <span className="hidden shrink-0 text-xs text-text-muted sm:inline">
              {issue.assignee_name === null
                ? 'Unassigned'
                : issue.assignee_name}
              , updated {dateLabel(issue.updated_at)}
            </span>
            {issue.status && <StatusChip status={issue.status} />}
          </li>
        ))}
      </ul>
    )}
    {hasMore && (
      <Button
        variant="ghost"
        size="sm"
        disabled={isPaging}
        onClick={onLoadMore}
      >
        {isPaging ? 'Loading' : 'Load more'}
      </Button>
    )}
  </section>
);

/** Renders the one issue or view a share token resolves to. */
const SharedTargetView: React.FC<{ token: string }> = ({ token }) => {
  const targetRead = usePolledQuery(
    ({ signal }) => getSharedTarget(token, signal),
    {
      parse: SharedTargetSchema,
      intervalMs: LOOKUP_POLL_MS,
      queryKey: sharedTargetKey(token),
    }
  );
  const target = targetRead.data;
  const issueRead = usePolledQuery(
    ({ signal }) => getSharedIssue(token, signal),
    {
      parse: SharedIssueSchema,
      intervalMs: LOOKUP_POLL_MS,
      enabled: target?.target_type === 'issue',
      queryKey: sharedIssueKey(token),
    }
  );
  const firstPage = usePolledQuery(
    ({ signal }) => listSharedViewIssues(token, { limit: PAGE_SIZE }, signal),
    {
      parse: SharedViewPageSchema,
      intervalMs: LOOKUP_POLL_MS,
      enabled: target !== null && target.target_type !== 'issue',
      queryKey: sharedViewKey(token),
    }
  );
  const [later, setLater] = useState<LaterPages>(NO_LATER_PAGES);
  const [isPaging, setIsPaging] = useState(false);
  const rows = mergeRows(firstPage.data?.issues ?? [], later.issues);
  const cursor = later.paged
    ? later.cursor
    : (firstPage.data?.next_cursor ?? null);
  const issue = issueRead.data;
  const state = loadState(
    targetRead,
    target?.target_type === 'issue' ? issueRead : firstPage
  );

  const loadMore = useCallback(() => {
    if (cursor === null || isPaging) return;
    setIsPaging(true);
    listSharedViewIssues(token, { cursor, limit: PAGE_SIZE })
      .then((page) => {
        setLater((held) => ({
          issues: mergeRows(held.issues, page.issues),
          cursor: page.next_cursor,
          paged: true,
        }));
      })
      .catch(() => undefined)
      .finally(() => {
        setIsPaging(false);
      });
  }, [token, cursor, isPaging]);

  if (state === 'loading') return <Opening />;

  if (state === 'missing' || target === null) {
    return (
      <Frame>
        <NotShared />
      </Frame>
    );
  }

  return (
    <Frame>
      <header className="space-y-1">
        <p className="text-xs text-text-muted">
          {target.workspace_name}, {target.team_name}
        </p>
        <h1 className="text-xl font-semibold">{target.title}</h1>
        <p className="text-sm text-text-muted">
          A read-only copy of this {target.target_type}, shared on{' '}
          {dateLabel(target.shared_at)}. It updates as the {target.target_type}{' '}
          changes.
        </p>
      </header>

      {target.target_type === 'issue' ? (
        issue === null ? (
          <NotShared />
        ) : (
          <SharedIssuePanel issue={issue} />
        )
      ) : (
        <SharedViewPanel
          issues={rows}
          hasMore={cursor !== null}
          isPaging={isPaging}
          onLoadMore={loadMore}
        />
      )}
    </Frame>
  );
};

/**
 * Moves the token out of the address and onto the history entry, then renders
 * what it opens. The view is keyed by the token, so opening another link in the
 * same tab starts afresh.
 */
const SharedView: React.FC = () => {
  const { token: pathToken } = useParams<{ token: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const arriving = addressShareToken(location.hash, pathToken);
  const token = heldShareToken(location.state);

  useEffect(() => {
    if (arriving === null) return;
    const held: ShareTokenState = { shareToken: arriving };
    void navigate(SHARED_PATH, { replace: true, state: held });
  }, [arriving, navigate]);

  if (arriving !== null) return <Opening />;
  if (token === null) {
    return (
      <Frame>
        <NotShared />
      </Frame>
    );
  }
  return <SharedTargetView key={token} token={token} />;
};

export default SharedView;
