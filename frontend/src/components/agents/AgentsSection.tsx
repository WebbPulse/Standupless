/**
 * The agents of one workspace, for an admin: the accounts software acts in the
 * workspace as. Each agent is listed with its handle, an Agent badge and its
 * status, and opens onto its own settings, where its API keys are minted and
 * revoked. Creating one is refused at the plan's agent limit, which the server
 * words, and deactivating one revokes its keys and frees its slot while the
 * work it did keeps its name.
 */

import type React from 'react';
import { useState } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  useMutationWithRefetch,
  usePolledQuery,
} from '@webbpulse/api-client/react';
import {
  createAgent,
  deactivateAgent,
  listAgents,
  updateAgent,
} from '../../api/agents';
import { dateLabel } from '../../lib/accessDisplay';
import { errorMessage } from '../../lib/errors';
import { agentsKey } from '../../lib/queryKeys';
import type {
  AgentCreate,
  AgentRead,
  AgentUpdate,
  WorkspaceRead,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Avatar from '../ui/avatar';
import Badge from '../ui/badge';
import Button from '../ui/button';
import Dialog from '../ui/dialog';
import Field from '../ui/field';
import { Textarea } from '@webbpulse/ui';
import Label from '../ui/label';
import Spinner from '../ui/spinner';
import AgentKeysPanel from './AgentKeysPanel';
import AgentWebhookPanel from './AgentWebhookPanel';
import { AgentReadArraySchema } from '../../api/derivedSchemas';

/** Props for AgentsSection: the workspace whose agents are shown. */
export interface AgentsSectionProps {
  workspace: WorkspaceRead;
}

/** How often the agent list is re-read while the page is open. */
const POLL_MS = 60000;

/** The editable fields of an agent, as the create and edit forms hold them. */
interface AgentDraft {
  name: string;
  fullName: string;
  description: string;
  /** The aliases as typed, separated by commas or spaces. */
  aliases: string;
}

/** An empty draft, for the create form. */
const EMPTY_DRAFT: AgentDraft = {
  name: '',
  fullName: '',
  description: '',
  aliases: '',
};

/**
 * The aliases a draft's text names, lowercased, without a leading `@` and
 * without repeats, in the order typed.
 *
 * @param text - The aliases as typed, separated by commas or spaces.
 * @returns The aliases.
 */
const parseAliases = (text: string): string[] => {
  const found: string[] = [];
  for (const part of text.split(/[\s,]+/)) {
    const alias = part.replace(/^@+/, '').toLowerCase();
    if (alias !== '' && !found.includes(alias)) found.push(alias);
  }
  return found;
};

/**
 * Whether two alias lists name the same aliases in the same order.
 *
 * @param a - One list.
 * @param b - The other.
 * @returns True when they match.
 */
const sameAliases = (a: readonly string[], b: readonly string[]): boolean =>
  a.length === b.length && a.every((alias, index) => alias === b[index]);

/**
 * A draft holding an agent's current values, for the edit form.
 *
 * @param agent - The agent being edited.
 * @returns The draft.
 */
const draftOf = (agent: AgentRead): AgentDraft => ({
  name: agent.name,
  fullName: agent.full_name,
  description: agent.description,
  aliases: (agent.aliases ?? []).join(', '),
});

/**
 * The create body a draft becomes, leaving out the optional fields left blank.
 *
 * @param draft - The create form's values.
 * @returns The body to send.
 */
const createBody = (draft: AgentDraft): AgentCreate => ({
  name: draft.name.trim(),
  ...(draft.fullName.trim() === '' ? {} : { full_name: draft.fullName.trim() }),
  ...(draft.description.trim() === ''
    ? {}
    : { description: draft.description.trim() }),
  ...(parseAliases(draft.aliases).length === 0
    ? {}
    : { aliases: parseAliases(draft.aliases) }),
});

/**
 * The update body carrying only the fields the draft changed.
 *
 * @param agent - The agent as it stands.
 * @param draft - The edit form's values.
 * @returns The body to send, empty when nothing changed.
 */
const updateBody = (agent: AgentRead, draft: AgentDraft): AgentUpdate => {
  const name = draft.name.trim();
  const fullName = draft.fullName.trim();
  const description = draft.description.trim();
  const aliases = parseAliases(draft.aliases);
  return {
    ...(name === agent.name ? {} : { name }),
    ...(fullName === agent.full_name ? {} : { full_name: fullName }),
    ...(description === agent.description ? {} : { description }),
    ...(sameAliases(aliases, agent.aliases ?? []) ? {} : { aliases }),
  };
};

/** Props for AgentFields: the form's id prefix, its values and the setter. */
interface AgentFieldsProps {
  idPrefix: string;
  draft: AgentDraft;
  onChange: (draft: AgentDraft) => void;
}

/**
 * The handle, name, description and alias inputs the create and edit forms
 * share.
 *
 * @param props - The id prefix, the values and the change handler.
 * @returns The inputs.
 */
const AgentFields: React.FC<AgentFieldsProps> = ({
  idPrefix,
  draft,
  onChange,
}) => (
  <div className="max-w-md space-y-4">
    <Field
      id={`${idPrefix}-name`}
      label="Handle"
      hint="The word a mention names the agent by: letters, digits, '-' or '_'."
      value={draft.name}
      maxLength={39}
      autoComplete="off"
      onChange={(event) => {
        onChange({ ...draft, name: event.target.value });
      }}
    />
    <Field
      id={`${idPrefix}-full-name`}
      label="Display name, optional"
      value={draft.fullName}
      maxLength={80}
      autoComplete="off"
      onChange={(event) => {
        onChange({ ...draft, fullName: event.target.value });
      }}
    />
    <div className="space-y-1">
      <Label htmlFor={`${idPrefix}-description`}>Description, optional</Label>
      <Textarea
        id={`${idPrefix}-description`}
        value={draft.description}
        maxLength={500}
        rows={2}
        onChange={(event) => {
          onChange({ ...draft, description: event.target.value });
        }}
      />
    </div>
    <Field
      id={`${idPrefix}-aliases`}
      label="Aliases, optional"
      hint="Extra handles a mention summons the agent by, such as a short form. Separate them with commas."
      value={draft.aliases}
      autoComplete="off"
      onChange={(event) => {
        onChange({ ...draft, aliases: event.target.value });
      }}
    />
  </div>
);

/** Props for AgentDetails: the workspace id and the agent it opens onto. */
interface AgentDetailsProps {
  workspaceId: string;
  agent: AgentRead;
}

/**
 * The settings an open agent row shows below it, one headed part each.
 *
 * @param props - The workspace id and the agent.
 * @returns The agent's settings.
 */
const AgentDetails: React.FC<AgentDetailsProps> = ({ workspaceId, agent }) => (
  <div className="space-y-6 border-t border-line px-3 py-4">
    <AgentKeysPanel workspaceId={workspaceId} agent={agent} />
    <AgentWebhookPanel workspaceId={workspaceId} agent={agent} />
  </div>
);

/**
 * Lists a workspace's agents and lets an admin create, edit, deactivate them
 * and manage their keys.
 *
 * @param props - The workspace.
 * @returns The section.
 */
export const AgentsSection: React.FC<AgentsSectionProps> = ({ workspace }) => {
  const auth = useQueryAuth();
  const queryKey = agentsKey(workspace.id);
  const [draft, setDraft] = useState<AgentDraft>(EMPTY_DRAFT);
  const [openId, setOpenId] = useState<string | null>(null);
  const [editing, setEditing] = useState<AgentRead | null>(null);
  const [editDraft, setEditDraft] = useState<AgentDraft>(EMPTY_DRAFT);
  const [deactivating, setDeactivating] = useState<AgentRead | null>(null);

  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => listAgents(workspace.id, signal),
    { parse: AgentReadArraySchema, intervalMs: POLL_MS, queryKey, auth }
  );

  const {
    mutate: create,
    isMutating: isCreating,
    error: createError,
  } = useMutationWithRefetch(
    (body: AgentCreate) => createAgent(workspace.id, body),
    queryKey
  );

  const {
    mutate: update,
    isMutating: isUpdating,
    error: updateError,
  } = useMutationWithRefetch(
    (args: { agentId: string; body: AgentUpdate }) =>
      updateAgent(workspace.id, args.agentId, args.body),
    queryKey
  );

  const {
    mutate: deactivate,
    isMutating: isDeactivating,
    error: deactivateError,
  } = useMutationWithRefetch(
    (agentId: string) => deactivateAgent(workspace.id, agentId),
    queryKey
  );

  const canCreate = draft.name.trim() !== '' && !isCreating;

  const onCreate = (event: React.FormEvent): void => {
    event.preventDefault();
    if (!canCreate) return;
    void create(createBody(draft))
      .then((agent) => {
        setDraft(EMPTY_DRAFT);
        setOpenId(agent.id);
      })
      .catch(() => undefined);
  };

  const startEdit = (agent: AgentRead): void => {
    setEditDraft(draftOf(agent));
    setEditing(agent);
  };

  const onSave = (event: React.FormEvent): void => {
    event.preventDefault();
    if (editing === null || editDraft.name.trim() === '') return;
    const body = updateBody(editing, editDraft);
    if (Object.keys(body).length === 0) {
      setEditing(null);
      return;
    }
    void update({ agentId: editing.id, body })
      .then(() => {
        setEditing(null);
      })
      .catch(() => undefined);
  };

  const confirmDeactivate = (): void => {
    if (deactivating === null) return;
    const agentId = deactivating.id;
    void deactivate(agentId)
      .then(() => {
        if (openId === agentId) setOpenId(null);
        setDeactivating(null);
      })
      .catch(() => undefined);
  };

  const agents = data ?? [];

  return (
    <section className="space-y-4">
      <div className="space-y-1">
        <h2 className="text-base font-semibold">Agents</h2>
        <p className="text-sm text-text-muted">
          An agent is an account software acts in this workspace as. It can be
          mentioned and assigned like a member, takes no seat, and writes with
          keys you mint for it here. Each plan allows a set number of agents.
        </p>
      </div>

      {error !== null && (
        <ErrorAlert
          message={errorMessage(error, 'Could not load the agents.')}
        />
      )}

      {isLoading && data === undefined ? (
        <Spinner />
      ) : agents.length === 0 ? (
        <p className="text-sm text-text-muted">
          This workspace has no agents yet.
        </p>
      ) : (
        <ul
          aria-label="Agents"
          className="divide-y divide-line rounded-md border border-line"
        >
          {agents.map((agent) => {
            const open = openId === agent.id;
            return (
              <li key={agent.id}>
                <div className="flex flex-wrap items-center gap-3 px-3 py-2">
                  <Avatar
                    name={agent.full_name === '' ? agent.name : agent.full_name}
                    src={agent.avatar_url}
                    size="md"
                    shape="square"
                  />
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-sm font-medium">
                        {agent.name}
                      </span>
                      <Badge tone="accent">Agent</Badge>
                      <Badge
                        tone={agent.status === 'active' ? 'success' : 'warning'}
                      >
                        {agent.status === 'active' ? 'Active' : 'Suspended'}
                      </Badge>
                    </div>
                    {agent.full_name !== '' && (
                      <p className="truncate text-xs text-text-muted">
                        {agent.full_name}
                      </p>
                    )}
                    {agent.description !== '' && (
                      <p className="truncate text-xs text-text-muted">
                        {agent.description}
                      </p>
                    )}
                    {(agent.aliases ?? []).length > 0 && (
                      <p className="truncate text-xs text-text-muted">
                        Also answers to{' '}
                        {(agent.aliases ?? [])
                          .map((alias) => `@${alias}`)
                          .join(', ')}
                      </p>
                    )}
                    <p className="text-xs text-text-faint">
                      Created {dateLabel(agent.created_at)}
                    </p>
                  </div>
                  <div className="flex items-center gap-1">
                    <Button
                      variant="secondary"
                      size="sm"
                      aria-expanded={open}
                      aria-label={`${open ? 'Hide' : 'Manage'} settings for ${agent.name}`}
                      onClick={() => {
                        setOpenId(open ? null : agent.id);
                      }}
                    >
                      {open ? 'Hide settings' : 'Settings'}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Edit ${agent.name}`}
                      onClick={() => {
                        startEdit(agent);
                      }}
                    >
                      Edit
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Deactivate ${agent.name}`}
                      onClick={() => {
                        setDeactivating(agent);
                      }}
                    >
                      Deactivate
                    </Button>
                  </div>
                </div>
                {open && (
                  <AgentDetails workspaceId={workspace.id} agent={agent} />
                )}
              </li>
            );
          })}
        </ul>
      )}

      <form
        className="space-y-4 rounded-md border border-line p-4"
        onSubmit={onCreate}
      >
        <h3 className="text-sm font-medium">Create an agent</h3>
        {createError !== null && (
          <ErrorAlert
            message={errorMessage(createError, 'Could not create the agent.')}
          />
        )}
        <AgentFields
          idPrefix="agent-create"
          draft={draft}
          onChange={setDraft}
        />
        <Button type="submit" variant="primary" disabled={!canCreate}>
          {isCreating ? 'Creating' : 'Create agent'}
        </Button>
      </form>

      <Dialog
        open={editing !== null}
        onClose={() => {
          setEditing(null);
        }}
        title={`Edit ${editing?.name ?? 'agent'}`}
      >
        <form className="space-y-4" onSubmit={onSave}>
          {updateError !== null && (
            <ErrorAlert
              message={errorMessage(updateError, 'Could not save the agent.')}
            />
          )}
          <AgentFields
            idPrefix="agent-edit"
            draft={editDraft}
            onChange={setEditDraft}
          />
          <div className="flex justify-end gap-2">
            <Button
              variant="ghost"
              onClick={() => {
                setEditing(null);
              }}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={isUpdating || editDraft.name.trim() === ''}
            >
              {isUpdating ? 'Saving' : 'Save'}
            </Button>
          </div>
        </form>
      </Dialog>

      <Dialog
        open={deactivating !== null}
        onClose={() => {
          setDeactivating(null);
        }}
        title={`Deactivate ${deactivating?.name ?? 'agent'}?`}
        size="sm"
      >
        <div className="space-y-4">
          <p className="text-sm text-text-muted">
            Every key that acts as this agent is revoked and it leaves the
            workspace, freeing its slot on the plan. Issues and comments it
            wrote keep its name. This cannot be undone.
          </p>
          {deactivateError !== null && (
            <ErrorAlert
              message={errorMessage(
                deactivateError,
                'Could not deactivate the agent.'
              )}
            />
          )}
          <div className="flex justify-end gap-2">
            <Button
              variant="ghost"
              onClick={() => {
                setDeactivating(null);
              }}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={isDeactivating}
              onClick={confirmDeactivate}
            >
              {isDeactivating ? 'Deactivating' : 'Deactivate agent'}
            </Button>
          </div>
        </div>
      </Dialog>
    </section>
  );
};

export default AgentsSection;
