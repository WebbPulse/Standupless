/**
 * A project's updates tab: a composer at the top for the people who may post,
 * then every update newest first, a page at a time behind "Load more".
 *
 * The composer stays a one line prompt until it is opened, so reading the feed
 * is not crowded by an empty editor. The page opens it from outside too, for
 * the due nudge and the command palette. Once the project's update is due by
 * its cadence, a banner above the composer says so and asks for a health call
 * with the write up. When someone posted in the last few minutes, a notice in
 * the composer names them, since the newest update is what sets the health, and
 * a post that raced another one says so once it lands.
 *
 * Document templates the parent offers show in the composer's template menu,
 * and the composer opens on the default update template's body when one is set.
 *
 * When the address carries `#update-<id>`, the feed scrolls to that update
 * once it has loaded, which is where email, webhook and inbox links land.
 */

import type React from 'react';
import { useEffect, useRef, useState } from 'react';
import { LuPencilLine } from 'react-icons/lu';
import { useLocation } from 'react-router-dom';
import type { StatusUpdateFeed } from '../../hooks/useProjectUpdates';
import { errorMessage } from '../../lib/errors';
import { personLabel, type Assignable } from '../../lib/issuePeople';
import {
  recentUpdateLine,
  recentUpdatesOf,
} from '../../lib/recentStatusUpdates';
import { showErrorToast, showToast } from '../../lib/toast';
import { updateDueLabel } from '../../lib/planningDisplay';
import type {
  ProjectHealth,
  ProjectUpdateDueState,
  TemplateRead,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Button from '../ui/button';
import EmptyState from '../ui/empty-state';
import { SkeletonRows } from '../ui/skeleton';
import ProjectUpdateCard, { type UpdateSubject } from './ProjectUpdateCard';
import ProjectUpdateEditor from './ProjectUpdateEditor';

/** The subject with its indefinite article, as the composer prompt reads it. */
const articled = (subject: UpdateSubject): string =>
  subject === 'initiative' ? 'an initiative' : 'a project';

/** The name an update's author reads as, or a neutral word for someone not on the list. */
const personLabelOf = (people: Assignable[], userId: string): string => {
  const person = people.find((each) => each.user_id === userId);
  return person === undefined ? 'Someone' : personLabel(person);
};

/** How the update list is named for assistive technology. */
const SUBJECT_LIST_LABELS: Record<UpdateSubject, string> = {
  project: 'Project updates',
  initiative: 'Initiative updates',
};

/** How often the composer's notice re-reads the clock, as often as the feed polls. */
const RECENT_NOTICE_TICK_MS = 30000;

/** Props for ProjectUpdatesFeed. */
export interface ProjectUpdatesFeedProps {
  feed: StatusUpdateFeed;
  people: Assignable[];
  /** What the updates are about, which the prompts and labels name. */
  subject?: UpdateSubject;
  /** Whether the reader may post an update. */
  canPost: boolean;
  /** The health a new update starts on, the project's own when it has one. */
  defaultHealth: ProjectHealth;
  composing: boolean;
  onComposingChange: (composing: boolean) => void;
  /** Where the project stands against its update cadence, or null when it never comes due. */
  dueState?: ProjectUpdateDueState | null;
  /** When the next update is due, or null. */
  dueAt?: string | null;
  /** The document templates the composer's menu offers. */
  templates?: TemplateRead[];
  /** The template whose body a new update opens with, or null. */
  defaultTemplate?: TemplateRead | null;
}

/** The composer and the list of one project's updates. */
export const ProjectUpdatesFeed: React.FC<ProjectUpdatesFeedProps> = ({
  feed,
  people,
  subject = 'project',
  canPost,
  defaultHealth,
  composing,
  onComposingChange,
  dueState = null,
  dueAt = null,
  templates = [],
  defaultTemplate = null,
}) => {
  const { hash } = useLocation();
  const scrolledTo = useRef<string | null>(null);
  const { updates, create } = feed;
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = setInterval(() => {
      setNow(Date.now());
    }, RECENT_NOTICE_TICK_MS);
    return () => {
      clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    if (!hash.startsWith('#update-') || scrolledTo.current === hash) return;
    const target = document.getElementById(hash.slice(1));
    if (target === null) return;
    scrolledTo.current = hash;
    if (typeof target.scrollIntoView === 'function') {
      target.scrollIntoView({ block: 'start' });
    }
  }, [hash, updates]);

  const post = (
    body: string,
    health: ProjectHealth,
    hideDetails: boolean
  ): Promise<boolean> =>
    create({ body, health, hide_details: hideDetails }).then(
      (made) => {
        const others = (made.recent_updates ?? []).map((other) =>
          recentUpdateLine(other.author_name ?? 'Someone', other, Date.now())
        );
        showToast(
          others.length === 0
            ? 'Update posted'
            : `Update posted. ${others.join(' ')} Check the two do not repeat each other.`
        );
        onComposingChange(false);
        return true;
      },
      (failure: unknown) => {
        showErrorToast(errorMessage(failure, 'Could not post that update.'));
        return false;
      }
    );

  const dueLabel = updateDueLabel(dueState);
  const recentLines = recentUpdatesOf(updates, now).map((update) =>
    recentUpdateLine(personLabelOf(people, update.author_id), update, now)
  );

  return (
    <div className="mx-auto w-full max-w-3xl space-y-4 px-4 py-8 lg:px-8">
      {dueLabel !== null && (
        <div
          role="status"
          className={
            dueState === 'overdue'
              ? 'rounded-md border border-line bg-danger-soft px-3 py-2 text-xs text-danger'
              : 'rounded-md border border-line bg-warning-soft px-3 py-2 text-xs text-warning'
          }
        >
          {dueLabel}
          {dueAt !== null && ` since ${dueAt.slice(0, 10)}`}
          {canPost
            ? `. Pick a health, on track, at risk or off track, and say how the ${subject} is going.`
            : '.'}
        </div>
      )}
      {canPost && composing && recentLines.length > 0 && (
        <div
          role="status"
          className="rounded-md border border-line bg-warning-soft px-3 py-2 text-xs text-warning"
        >
          {recentLines.join(' ')} Read it before posting, because the newest
          update sets the {subject}&apos;s health.
        </div>
      )}
      {canPost &&
        (composing ? (
          <ProjectUpdateEditor
            key={`${defaultHealth}:${defaultTemplate?.id ?? ''}`}
            people={people}
            initialHealth={defaultHealth}
            initialBody={defaultTemplate?.body ?? ''}
            templates={templates}
            submitLabel="Post update"
            busyLabel="Posting"
            ariaLabel={`Write ${articled(subject)} update`}
            autoFocus
            clearOnSubmit
            withDetailsToggle
            {...(feed.draftTarget === undefined
              ? {}
              : { draftTarget: feed.draftTarget })}
            onSubmit={post}
            onCancel={() => {
              onComposingChange(false);
            }}
          />
        ) : (
          <button
            type="button"
            onClick={() => {
              onComposingChange(true);
            }}
            className="flex w-full items-center gap-2 rounded-lg border border-line bg-surface px-3 py-2.5 text-left text-sm text-text-faint transition-colors duration-100 hover:border-line-strong hover:text-text-muted focus-visible:ring-1 focus-visible:ring-accent focus-visible:outline-none"
          >
            <LuPencilLine aria-hidden="true" className="h-4 w-4" />
            Write {articled(subject)} update...
          </button>
        ))}

      {feed.error !== null && feed.error !== undefined && (
        <ErrorAlert
          message={errorMessage(feed.error, 'Could not load the updates.')}
        />
      )}

      {feed.isLoading && updates.length === 0 ? (
        <SkeletonRows label="Loading updates" />
      ) : updates.length === 0 ? (
        <EmptyState
          message={
            canPost
              ? `No updates yet. Share how the ${subject} is going and whether it is on track.`
              : 'No updates yet.'
          }
        />
      ) : (
        <ol aria-label={SUBJECT_LIST_LABELS[subject]} className="space-y-3">
          {updates.map((update) => (
            <li key={update.update_id}>
              <ProjectUpdateCard
                update={update}
                people={people}
                subject={subject}
                onEdit={feed.edit}
                onDelete={feed.remove}
              />
            </li>
          ))}
        </ol>
      )}

      {feed.hasMore && (
        <div className="flex justify-center">
          <Button
            variant="secondary"
            size="sm"
            disabled={feed.isPaging}
            onClick={feed.loadMore}
          >
            {feed.isPaging ? 'Loading' : 'Load more'}
          </Button>
        </div>
      )}
    </div>
  );
};

export default ProjectUpdatesFeed;
