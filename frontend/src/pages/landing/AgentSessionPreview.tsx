/**
 * A static picture of an agent session for the home page, drawn from the same
 * avatar, badges and state words the real session card uses. Nothing in it is
 * live and it is hidden from assistive technology, with one sentence
 * describing it instead.
 */

import type React from 'react';
import {
  LuCircleCheck,
  LuCircleDot,
  LuCircleStop,
  LuTerminal,
} from 'react-icons/lu';
import AgentBadge from '../../components/agents/AgentBadge';
import Avatar from '../../components/ui/avatar';
import { Badge } from '../../components/ui/badge';
import { StatusIcon } from '../../components/ui/StatusIcon';
import { STATE_CHIPS } from '../../lib/agentSessionDisplay';

/** One step of the pictured agent's plan. */
interface PreviewStep {
  content: string;
  done: boolean;
}

const PLAN: PreviewStep[] = [
  { content: 'Find where search requests are handled', done: true },
  { content: 'Add a token bucket for each API key', done: true },
  { content: 'Cover the limit with tests', done: false },
];

const ACTIONS: string[] = [
  'Reading api/search.py',
  'Running pytest tests/test_search.py',
];

/** A still of an agent session awaiting an answer, under the issue it is on. */
export const AgentSessionPreview: React.FC = () => (
  <figure>
    <figcaption className="sr-only">
      A preview of an agent session on an issue, showing the agent's plan, its
      steps and a question it needs answered.
    </figcaption>
    <div
      aria-hidden="true"
      className="pointer-events-none space-y-4 rounded-xl border border-line-strong bg-bg p-4 shadow-[0_32px_80px_-24px_rgba(0,0,0,0.7)] select-none sm:p-5"
    >
      <div className="flex items-center gap-2 text-sm">
        <StatusIcon status={{ category: 'started' }} />
        <span className="font-mono text-xs text-text-faint">ENG-214</span>
        <span className="min-w-0 flex-1 truncate font-medium text-text">
          Rate limit the public search endpoint
        </span>
      </div>
      <div className="space-y-3 rounded-lg border border-line bg-surface p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Avatar name="Build agent" size="sm" />
          <span className="text-sm font-medium text-text">Build agent</span>
          <AgentBadge />
          <Badge tone={STATE_CHIPS.awaiting_input.tone}>
            {STATE_CHIPS.awaiting_input.label}
          </Badge>
        </div>
        <ul className="space-y-1">
          {PLAN.map((step) => (
            <li key={step.content} className="flex items-start gap-2 text-xs">
              {step.done ? (
                <LuCircleCheck className="mt-0.5 h-3.5 w-3.5 shrink-0 text-success" />
              ) : (
                <LuCircleDot className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
              )}
              <span
                className={
                  step.done ? 'text-text-muted line-through' : 'text-text'
                }
              >
                {step.content}
              </span>
            </li>
          ))}
        </ul>
        <ul className="space-y-2">
          {ACTIONS.map((action) => (
            <li
              key={action}
              className="flex items-start gap-2 text-xs text-text-muted"
            >
              <LuTerminal className="mt-0.5 h-3 w-3 shrink-0 text-text-faint" />
              <code className="min-w-0 flex-1 font-mono break-words">
                {action}
              </code>
            </li>
          ))}
        </ul>
        <div className="rounded-md border border-warning bg-warning-soft px-3 py-2 text-sm text-text">
          <p className="mb-1 text-2xs font-medium text-warning">
            Needs your input
          </p>
          Should signed in requests share the same limit?
        </div>
        <div className="flex items-center justify-between gap-2 rounded-md border border-line-strong px-3 py-2 text-sm text-text-faint">
          Reply to the agent
          <span className="flex items-center gap-1 text-xs text-text-muted">
            <LuCircleStop className="h-3.5 w-3.5" />
            Stop
          </span>
        </div>
      </div>
    </div>
  </figure>
);

export default AgentSessionPreview;
