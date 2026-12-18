/**
 * The pieces the workspace home is drawn from: the section frame and the one
 * line rows for open pull requests, review requests and inbox
 * notifications, plus the setup
 * checklist a new workspace sees. Every row takes the same keyboard props an
 * issue row does, so j and k walk the whole page as one list.
 */

import type React from 'react';
import {
  LuCheck,
  LuChevronRight,
  LuGithub,
  LuUserPlus,
  LuUsers,
} from 'react-icons/lu';
import { Link } from 'react-router-dom';
import { Kbd } from '../../../components/ui/badge';
import RelativeTime from '../../../components/ui/relative-time';
import { cn } from '@webbpulse/ui';
import {
  ciStateStyle,
  reviewStateStyle,
  type StatusStyle,
} from '../../../lib/pullRequestStacks';
import { pullRequestStateStyle } from '../../../lib/pullRequestState';
import type {
  HomePullRequestItem,
  NotificationRead,
  ReviewItemRead,
} from '../../../types/Api';

/** The keyboard props every home row takes. */
export interface HomeRowProps {
  isActive: boolean;
  rowRef: (node: HTMLElement | null) => void;
  onPointerEnter: () => void;
}

/** The look of a one line row, matching an issue row's height and highlight. */
const rowClass = (isActive: boolean, tall = false): string =>
  cn(
    'relative flex items-center gap-2.5 border-b border-line px-4 text-sm transition-colors duration-100 last:border-b-0 hover:bg-surface',
    tall ? 'py-2.5' : 'h-row',
    isActive &&
      'bg-surface before:absolute before:inset-y-0 before:left-0 before:w-0.5 before:bg-accent'
  );

/** A section of the home with its heading row. */
export const HomeSection: React.FC<{
  id: string;
  title: string;
  count?: string | undefined;
  meta?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
}> = ({ id, title, count, meta, action, children }) => (
  <section
    aria-labelledby={id}
    className="overflow-hidden rounded-md border border-line bg-bg"
  >
    <header className="flex h-9 items-center gap-2 border-b border-line bg-surface px-4">
      <h2 id={id} className="text-xs font-medium text-text">
        {title}
      </h2>
      {count !== undefined && (
        <span className="text-xs text-text-faint tabular-nums">{count}</span>
      )}
      {meta}
      <span className="flex-1" />
      {action}
    </header>
    {children}
  </section>
);

/** The small link a section heading carries to its full page. */
export const SectionLink: React.FC<{
  to: string;
  children: React.ReactNode;
}> = ({ to, children }) => (
  <Link
    to={to}
    className="inline-flex items-center gap-0.5 rounded-xs text-xs text-text-muted transition-colors hover:text-text"
  >
    {children}
    <LuChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
  </Link>
);

/** The heading above one group of rows inside a section. */
export const GroupHeading: React.FC<{
  label: string;
  total: number;
  tone: 'danger' | 'warning' | 'neutral';
}> = ({ label, total, tone }) => (
  <li
    role="presentation"
    className="flex h-7 items-center gap-2 border-b border-line bg-bg px-4 text-2xs font-medium text-text-muted lg:px-6"
  >
    <span
      aria-hidden="true"
      className={cn(
        'h-1.5 w-1.5 rounded-full',
        tone === 'danger'
          ? 'bg-danger'
          : tone === 'warning'
            ? 'bg-warning'
            : 'bg-text-faint'
      )}
    />
    <span>{label}</span>
    <span className="text-text-faint tabular-nums">{total}</span>
  </li>
);

/** A quiet one or two line note for a section with nothing to show. */
export const SectionNote: React.FC<{
  children: React.ReactNode;
  action?: React.ReactNode;
}> = ({ children, action }) => (
  <div className="flex items-center gap-3 px-4 py-3 text-xs text-text-muted">
    <span className="min-w-0 flex-1">{children}</span>
    {action}
  </div>
);

/** One small review or check icon, named for screen readers. */
const StatusGlyph: React.FC<{ style: StatusStyle | null; kind: string }> = ({
  style,
  kind,
}) => {
  if (style === null) return null;
  const Icon = style.icon;
  return (
    <span
      role="img"
      aria-label={style.label}
      title={style.label}
      data-status={kind}
      className="inline-flex shrink-0"
    >
      <Icon
        aria-hidden="true"
        className={cn('h-3.5 w-3.5', style.colorClass)}
      />
    </span>
  );
};

/** An open pull request on the caller's work, with its review and checks. */
export const PullRequestRow: React.FC<
  HomeRowProps & { item: HomePullRequestItem; href: string }
> = ({ item, href, isActive, rowRef, onPointerEnter }) => {
  const pr = item.pull_request;
  const state = pullRequestStateStyle(pr.state);
  const StateIcon = state.icon;
  const repo = pr.repository_full_name.split('/').pop() ?? '';
  return (
    <li
      ref={rowRef}
      aria-current={isActive ? 'true' : undefined}
      onPointerEnter={onPointerEnter}
      className={rowClass(isActive)}
    >
      <StateIcon
        className={cn('h-3.5 w-3.5 shrink-0', state.colorClass)}
        aria-label={state.label}
        role="img"
      />
      <span className="w-16 shrink-0 truncate text-xs text-text-faint tabular-nums">
        {item.issue.key}
      </span>
      <Link
        to={href}
        data-hover="parent"
        className="min-w-0 flex-1 truncate text-text after:absolute after:inset-0"
      >
        {pr.title !== '' ? pr.title : item.issue.title}
      </Link>
      <StatusGlyph style={reviewStateStyle(pr.review_state)} kind="review" />
      <StatusGlyph style={ciStateStyle(pr.ci_state, pr.state)} kind="ci" />
      <a
        href={pr.url}
        target="_blank"
        rel="noreferrer"
        className="relative z-10 hidden shrink-0 text-xs text-text-faint tabular-nums hover:text-text sm:inline"
      >
        {`${repo}#${String(pr.number)}`}
      </a>
    </li>
  );
};

/** One pull request waiting on the caller's review, opening its first linked issue or the Reviews page. */
export const ReviewRow: React.FC<
  HomeRowProps & { item: ReviewItemRead; href: string }
> = ({ item, href, isActive, rowRef, onPointerEnter }) => {
  const state = pullRequestStateStyle(item.state);
  const StateIcon = state.icon;
  const repo = item.repository_full_name.split('/').pop() ?? '';
  return (
    <li
      ref={rowRef}
      aria-current={isActive ? 'true' : undefined}
      onPointerEnter={onPointerEnter}
      className={rowClass(isActive)}
    >
      <StateIcon
        className={cn('h-3.5 w-3.5 shrink-0', state.colorClass)}
        aria-label={state.label}
        role="img"
      />
      <Link
        to={href}
        data-hover="parent"
        className="min-w-0 flex-1 truncate text-text after:absolute after:inset-0"
      >
        {item.title}
      </Link>
      <span className="hidden shrink-0 text-xs text-text-faint xl:inline">
        {item.author_login}
      </span>
      <StatusGlyph style={ciStateStyle(item.ci_state, item.state)} kind="ci" />
      <a
        href={item.url}
        target="_blank"
        rel="noreferrer"
        className="relative z-10 hidden shrink-0 text-xs text-text-faint tabular-nums hover:text-text sm:inline"
      >
        {`${repo}#${String(item.number)}`}
      </a>
    </li>
  );
};

const NOTIFICATION_VERBS: Partial<Record<NotificationRead['kind'], string>> = {
  assigned: 'assigned you',
  mentioned: 'mentioned you',
  commented: 'commented',
  status_changed: 'changed status',
  subscribed: 'subscribed you',
  project_update: 'posted an update',
  project_update_comment: 'replied to an update',
  project_update_due: 'Update due',
  initiative_update_due: 'Initiative update due',
  due_soon: 'Due soon',
  overdue: 'Overdue',
  reminder: 'Reminder',
  standup_digest: 'Standup digest',
  sla_at_risk: 'SLA at risk',
  sla_breached: 'SLA breached',
  review_requested: 'requested your review',
  triage_new: 'New in triage',
  view_issue_added: 'New issue in view',
  view_project_added: 'New project in view',
  project_lead_assigned: 'made you project lead',
  project_member_added: 'added you to a project',
  initiative_owner_assigned: 'made you initiative owner',
  reaction: 'reacted to your comment',
  issue_completed: 'completed',
  issue_cancelled: 'canceled',
  priority_urgent: 'marked as urgent',
  blocking_changed: 'changed blocking',
  document_comment: 'commented on a document',
  team_issue_created: 'created an issue',
};

/** One unread notification. */
export const InboxRow: React.FC<
  HomeRowProps & { item: NotificationRead; href: string }
> = ({ item, href, isActive, rowRef, onPointerEnter }) => {
  const verb = NOTIFICATION_VERBS[item.kind] ?? 'Notice';
  const fromPerson = /^[a-z]/.test(verb);
  const subject =
    item.issue_title !== ''
      ? item.issue_title
      : (item.project_name ??
        item.initiative_name ??
        item.document_title ??
        item.issue_key);
  return (
    <li
      ref={rowRef}
      aria-current={isActive ? 'true' : undefined}
      onPointerEnter={onPointerEnter}
      className={cn(rowClass(isActive, true), 'flex-col items-stretch gap-0.5')}
    >
      <div className="flex items-center gap-2">
        <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-accent" />
        <Link
          to={href}
          data-hover="parent"
          className="min-w-0 flex-1 truncate text-text after:absolute after:inset-0"
        >
          {subject}
        </Link>
        <RelativeTime
          value={item.created_at}
          className="shrink-0 text-xs text-text-faint"
        />
      </div>
      <p className="truncate pl-3.5 text-xs text-text-faint">
        {fromPerson ? `${item.actor_name} ${verb}` : verb}
        {item.issue_key !== '' ? ` · ${item.issue_key}` : ''}
      </p>
    </li>
  );
};

/** One step of the new workspace checklist. */
export interface SetupStep {
  id: string;
  title: string;
  detail: string;
  done: boolean;
  icon: 'team' | 'invite' | 'github';
  action: React.ReactNode;
}

const STEP_ICONS: Record<SetupStep['icon'], React.ReactNode> = {
  team: <LuUsers className="h-4 w-4" aria-hidden="true" />,
  invite: <LuUserPlus className="h-4 w-4" aria-hidden="true" />,
  github: <LuGithub className="h-4 w-4" aria-hidden="true" />,
};

/** The steps a new workspace takes before the home has anything to show. */
export const SetupChecklist: React.FC<{ steps: SetupStep[] }> = ({ steps }) => {
  const done = steps.filter((step) => step.done).length;
  return (
    <HomeSection
      id="home-setup"
      title="Set up your workspace"
      count={`${String(done)} of ${String(steps.length)}`}
    >
      <ol>
        {steps.map((step) => (
          <li
            key={step.id}
            className="flex items-center gap-3 border-b border-line px-4 py-3 last:border-b-0"
          >
            <span
              className={cn(
                'flex h-7 w-7 shrink-0 items-center justify-center rounded-full border',
                step.done
                  ? 'border-success bg-success-soft text-success'
                  : 'border-line text-text-muted'
              )}
            >
              {step.done ? (
                <LuCheck className="h-4 w-4" aria-hidden="true" />
              ) : (
                STEP_ICONS[step.icon]
              )}
            </span>
            <div className="min-w-0 flex-1">
              <p
                className={cn(
                  'text-sm font-medium',
                  step.done ? 'text-text-faint line-through' : 'text-text'
                )}
              >
                {step.title}
                {step.done && <span className="sr-only"> (done)</span>}
              </p>
              <p className="text-xs text-text-muted">{step.detail}</p>
            </div>
            {!step.done && step.action}
          </li>
        ))}
      </ol>
    </HomeSection>
  );
};

/** The keys the home answers to, shown once under the page. */
export const KeyHints: React.FC = () => (
  <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-2xs text-text-faint">
    <span className="flex items-center gap-1">
      <Kbd>J</Kbd>
      <Kbd>K</Kbd> move
    </span>
    <span className="flex items-center gap-1">
      <Kbd>Shift</Kbd>
      <Kbd>J</Kbd>
      <Kbd>K</Kbd> next or previous section
    </span>
    <span className="flex items-center gap-1">
      <Kbd>Enter</Kbd> open
    </span>
    <span className="flex items-center gap-1">
      <Kbd>C</Kbd> new issue
    </span>
  </p>
);
