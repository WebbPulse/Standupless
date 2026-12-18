/**
 * One agent session in the issue timeline, drawn as Linear draws its agent
 * session card: the agent with its badge and the session's state, the plan
 * as a checklist, the links the agent offers, and the activity stream. A
 * response or a question the agent asks reads in full; its thoughts and
 * actions read as compact lines that fold away. A person who may comment can
 * reply, which prompts the agent, and stop a session that is still working.
 */

import type React from 'react';
import { useId, useState } from 'react';
import {
  LuChevronDown,
  LuChevronRight,
  LuCircle,
  LuCircleAlert,
  LuCircleCheck,
  LuCircleDot,
  LuCircleStop,
  LuCircleX,
  LuExternalLink,
  LuLightbulb,
  LuTerminal,
} from 'react-icons/lu';
import type { IconType } from 'react-icons';
import { invalidateQueries } from '@webbpulse/api-client/react';
import {
  agentActivitiesKey,
  isTerminal,
  issueAgentSessionsKey,
  postAgentPrompt,
  type AgentActivity,
  type AgentSession,
  type PlanStepStatus,
  type WorkspaceAgent,
} from '../../api/agentSessions';
import { useAgentActivities } from '../../hooks/useAgentSessions';
import {
  actionLine,
  isProminent,
  STATE_CHIPS,
  visibleActivities,
} from '../../lib/agentSessionDisplay';
import { cn, Textarea } from '@webbpulse/ui';
import { errorMessage } from '../../lib/errors';
import {
  personAvatar,
  personLabel,
  type Assignable,
} from '../../lib/issuePeople';
import { showErrorToast } from '../../lib/toast';
import Avatar from '../ui/avatar';
import { Badge } from '../ui/badge';
import Button from '../ui/button';
import Markdown from '../ui/markdown';
import RelativeTime from '../ui/relative-time';
import AgentBadge from './AgentBadge';

/** Props for AgentSessionCard. */
export interface AgentSessionCardProps {
  workspaceId: string;
  session: AgentSession;
  /** The agent account the session belongs to, once the workspace's agents are read. */
  agent: WorkspaceAgent | undefined;
  /** The people prompts resolve their authors against. */
  people: Assignable[];
  /** Whether the caller may reply to and stop the session. */
  canComment: boolean;
}

/** The glyph and tint each plan step status draws with. */
const STEP_GLYPHS: Record<
  PlanStepStatus,
  { icon: IconType; className: string }
> = {
  pending: { icon: LuCircle, className: 'text-text-faint' },
  in_progress: { icon: LuCircleDot, className: 'text-accent' },
  completed: { icon: LuCircleCheck, className: 'text-success' },
  canceled: { icon: LuCircleX, className: 'text-text-faint' },
};

/** The words a plan step status is announced with. */
const STEP_SPOKEN: Record<PlanStepStatus, string> = {
  pending: 'Pending',
  in_progress: 'In progress',
  completed: 'Completed',
  canceled: 'Canceled',
};

/**
 * The agent's plan as a checklist.
 *
 * @param props - The session's plan.
 * @returns The list, or nothing for an empty plan.
 */
const PlanList: React.FC<{ plan: AgentSession['plan'] }> = ({ plan }) => {
  if (plan.length === 0) return null;
  return (
    <ul aria-label="Plan" className="space-y-1">
      {plan.map((step, place) => {
        const glyph = STEP_GLYPHS[step.status];
        const Icon = glyph.icon;
        return (
          <li
            key={`${String(place)}-${step.content}`}
            className="flex items-start gap-2 text-xs"
          >
            <Icon
              aria-hidden="true"
              className={cn('mt-0.5 h-3.5 w-3.5 shrink-0', glyph.className)}
            />
            <span className="sr-only">{`${STEP_SPOKEN[step.status]}: `}</span>
            <span
              className={cn(
                'min-w-0 flex-1',
                step.status === 'completed' || step.status === 'canceled'
                  ? 'text-text-muted line-through'
                  : 'text-text'
              )}
            >
              {step.content}
            </span>
          </li>
        );
      })}
    </ul>
  );
};

/**
 * The links the agent offers out of its session.
 *
 * @param props - The session's links.
 * @returns The links, or nothing when there are none.
 */
const ExternalLinks: React.FC<{ links: AgentSession['external_urls'] }> = ({
  links,
}) => {
  if (links.length === 0) return null;
  return (
    <ul aria-label="Links" className="flex flex-wrap gap-2">
      {links.map((link) => (
        <li key={link.url}>
          <a
            href={link.url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 rounded-xs text-xs text-accent hover:underline"
          >
            <LuExternalLink aria-hidden="true" className="h-3 w-3" />
            {link.label}
          </a>
        </li>
      ))}
    </ul>
  );
};

/**
 * One activity, drawn by its type.
 *
 * @param props - The activity and the people prompts resolve against.
 * @returns The row.
 */
const ActivityRow: React.FC<{
  activity: AgentActivity;
  people: Assignable[];
}> = ({ activity, people }) => {
  const body = activity.content.body ?? '';
  switch (activity.content.type) {
    case 'thought':
      return (
        <li
          data-activity="thought"
          className="flex items-start gap-2 text-xs text-text-muted"
        >
          <LuLightbulb
            aria-hidden="true"
            className="mt-0.5 h-3 w-3 shrink-0 text-text-faint"
          />
          <span className="min-w-0 flex-1 whitespace-pre-wrap">{body}</span>
        </li>
      );
    case 'action':
      return (
        <li
          data-activity="action"
          className="flex items-start gap-2 text-xs text-text-muted"
        >
          <LuTerminal
            aria-hidden="true"
            className="mt-0.5 h-3 w-3 shrink-0 text-text-faint"
          />
          <code className="min-w-0 flex-1 font-mono break-words">
            {actionLine(activity)}
          </code>
        </li>
      );
    case 'response':
      return (
        <li data-activity="response" className="text-sm text-text">
          <Markdown source={body} density="compact" />
        </li>
      );
    case 'elicitation':
      return (
        <li
          data-activity="elicitation"
          className="rounded-md border border-warning bg-warning-soft px-3 py-2 text-sm text-text"
        >
          <p className="mb-1 text-2xs font-medium text-warning">
            Needs your input
          </p>
          <Markdown source={body} density="compact" />
        </li>
      );
    case 'error':
      return (
        <li
          data-activity="error"
          className="flex items-start gap-2 rounded-md bg-danger-soft px-3 py-2 text-sm text-danger"
        >
          <LuCircleAlert
            aria-hidden="true"
            className="mt-0.5 h-3.5 w-3.5 shrink-0"
          />
          <span className="min-w-0 flex-1 whitespace-pre-wrap">{body}</span>
        </li>
      );
    case 'prompt': {
      const author = people.find(
        (person) => person.user_id === activity.author_id
      );
      const name = personLabel(author);
      return (
        <li data-activity="prompt" className="flex items-start gap-2">
          <Avatar name={name} src={personAvatar(author)} size="sm" />
          <div className="min-w-0 flex-1 rounded-md bg-raised px-3 py-2 text-sm text-text">
            <p className="mb-0.5 text-xs font-medium text-text">
              {name}
              {activity.signal === 'stop' && (
                <span className="font-normal text-text-faint">
                  {' '}
                  asked the agent to stop
                </span>
              )}
            </p>
            {body !== '' && <Markdown source={body} density="compact" />}
          </div>
        </li>
      );
    }
  }
};

/**
 * The reply box and the stop control, for a caller who may comment.
 *
 * @param props - The session and whether it is still working.
 * @returns The controls.
 */
const SessionReply: React.FC<{
  workspaceId: string;
  session: AgentSession;
}> = ({ workspaceId, session }) => {
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const fieldId = useId();
  const working = !isTerminal(session.state);

  const send = (body: string, signal: 'stop' | null): void => {
    setBusy(true);
    postAgentPrompt(workspaceId, session.id, body, signal)
      .then(
        () => {
          if (signal === null) setDraft('');
          invalidateQueries(agentActivitiesKey(session.id));
          invalidateQueries(issueAgentSessionsKey(session.issue_id));
        },
        (failure: unknown) => {
          showErrorToast(
            errorMessage(
              failure,
              signal === 'stop'
                ? 'Could not stop the agent.'
                : 'Could not send the reply.'
            )
          );
        }
      )
      .finally(() => {
        setBusy(false);
      });
  };

  const reply = (): void => {
    const body = draft.trim();
    if (body === '' || busy) return;
    send(body, null);
  };

  return (
    <form
      className="space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        reply();
      }}
    >
      <label htmlFor={fieldId} className="sr-only">
        Reply to the agent
      </label>
      <Textarea
        id={fieldId}
        value={draft}
        placeholder="Reply to the agent"
        className="min-h-14"
        onChange={(event) => {
          setDraft(event.target.value);
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
            event.preventDefault();
            reply();
          }
        }}
      />
      <div className="flex items-center justify-end gap-2">
        {working && (
          <Button
            variant="ghost"
            size="sm"
            disabled={busy}
            onClick={() => {
              send('Stop', 'stop');
            }}
          >
            <LuCircleStop aria-hidden="true" className="h-3.5 w-3.5" />
            Stop
          </Button>
        )}
        <Button
          type="submit"
          variant="primary"
          size="sm"
          disabled={busy || draft.trim() === ''}
        >
          Reply
        </Button>
      </div>
    </form>
  );
};

/**
 * An agent session as a card.
 *
 * @param props - The session, its agent and what the caller may do.
 * @returns The card.
 */
export const AgentSessionCard: React.FC<AgentSessionCardProps> = ({
  workspaceId,
  session,
  agent,
  people,
  canComment,
}) => {
  const activities = useAgentActivities(workspaceId, session);
  const [chosenOpen, setChosenOpen] = useState<boolean | null>(null);
  const open = chosenOpen ?? !isTerminal(session.state);
  const shown = visibleActivities(activities.data);
  const steps = shown.filter((activity) => !isProminent(activity)).length;
  const drawn = open ? shown : shown.filter(isProminent);
  const chip = STATE_CHIPS[session.state];
  const name =
    agent === undefined
      ? 'Agent'
      : agent.full_name.trim() === ''
        ? agent.name
        : agent.full_name;
  const Chevron = open ? LuChevronDown : LuChevronRight;

  return (
    <article
      aria-label={`${name} session`}
      className="space-y-3 rounded-lg border border-line bg-surface p-3"
    >
      <header className="flex flex-wrap items-center gap-2">
        <Avatar name={name} src={agent?.avatar_url ?? null} size="sm" />
        <span className="text-sm font-medium text-text">{name}</span>
        <AgentBadge />
        <Badge tone={chip.tone} data-testid="session-state">
          {chip.label}
        </Badge>
        <span className="ml-auto text-xs text-text-faint">
          <RelativeTime value={session.created_at} />
        </span>
      </header>

      <PlanList plan={session.plan} />
      <ExternalLinks links={session.external_urls} />

      {steps > 0 && (
        <button
          type="button"
          aria-expanded={open}
          className="inline-flex items-center gap-1 rounded-xs text-xs text-text-faint hover:text-text"
          onClick={() => {
            setChosenOpen(!open);
          }}
        >
          <Chevron aria-hidden="true" className="h-3 w-3" />
          {open
            ? 'Hide steps'
            : `Show ${String(steps)} ${steps === 1 ? 'step' : 'steps'}`}
        </button>
      )}

      {activities.hasEarlier && (
        <button
          type="button"
          disabled={activities.isLoadingEarlier}
          className="inline-flex items-center gap-1 rounded-xs text-xs text-text-faint hover:text-text disabled:opacity-60"
          onClick={activities.loadEarlier}
        >
          {activities.isLoadingEarlier
            ? 'Loading earlier activity'
            : 'Show earlier activity'}
        </button>
      )}

      {drawn.length > 0 && (
        <ol aria-label="Session activity" className="space-y-2">
          {drawn.map((activity) => (
            <ActivityRow
              key={activity.id}
              activity={activity}
              people={people}
            />
          ))}
        </ol>
      )}

      {canComment && (
        <SessionReply workspaceId={workspaceId} session={session} />
      )}
    </article>
  );
};

export default AgentSessionCard;
