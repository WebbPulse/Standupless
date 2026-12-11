/**
 * The API keys that act as one agent, the form that mints one, and the notice
 * that shows a new key's secret exactly once.
 *
 * A key minted here acts as the agent, not as the admin who minted it, so what
 * it writes is the agent's and it keeps working whatever happens to that admin.
 * The secret comes back from the mint and from nothing else, so it is held in
 * state and shown through the shared one-time secret notice until dismissed.
 */

import type React from 'react';
import { useState } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  useMutationWithRefetch,
  usePolledQuery,
} from '@webbpulse/api-client/react';
import {
  createAgentApiKey,
  listAgentApiKeys,
  revokeAgentApiKey,
} from '../../api/agents';
import {
  MAX_EXPIRY_DAYS,
  MIN_EXPIRY_DAYS,
  dateLabel,
  keyStateLabel,
  parseExpiryDays,
} from '../../lib/accessDisplay';
import { errorMessage } from '../../lib/errors';
import { agentApiKeysKey } from '../../lib/queryKeys';
import {
  API_KEY_SCOPES,
  type AgentApiKeyCreate,
  type AgentRead,
  type ApiKeyCreatedRead,
  type ApiKeyRead,
  type ApiKeyScope,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Badge from '../ui/badge';
import Button from '../ui/button';
import Checkbox from '../ui/checkbox';
import Dialog from '../ui/dialog';
import Field from '../ui/field';
import OneTimeSecretNotice from '../ui/one-time-secret';
import Spinner from '../ui/spinner';
import { ApiKeyReadArraySchema } from '../../api/derivedSchemas';

/** Props for AgentKeysPanel: the workspace and the agent whose keys are shown. */
export interface AgentKeysPanelProps {
  workspaceId: string;
  agent: AgentRead;
}

/** How often the key list is re-read while the panel is open. */
const POLL_MS = 60000;

/** The scope a new key starts with, the same default the workspace key form uses. */
const DEFAULT_SCOPES: readonly ApiKeyScope[] = ['issues:read'];

/**
 * The badge tone for a key's state label.
 *
 * @param state - The label `keyStateLabel` gave the key.
 * @returns The tone to draw it in.
 */
const stateTone = (state: string): 'success' | 'danger' | 'warning' =>
  state === 'Active' ? 'success' : state === 'Revoked' ? 'danger' : 'warning';

/**
 * Lists, mints and revokes the keys of one agent, and shows a new secret once.
 *
 * @param props - The workspace id and the agent.
 * @returns The panel.
 */
export const AgentKeysPanel: React.FC<AgentKeysPanelProps> = ({
  workspaceId,
  agent,
}) => {
  const auth = useQueryAuth();
  const queryKey = agentApiKeysKey(workspaceId, agent.id);
  const [name, setName] = useState('');
  const [scopes, setScopes] = useState<ApiKeyScope[]>([...DEFAULT_SCOPES]);
  const [expiry, setExpiry] = useState('');
  const [expiryError, setExpiryError] = useState<string | null>(null);
  const [minted, setMinted] = useState<ApiKeyCreatedRead | null>(null);
  const [revoking, setRevoking] = useState<ApiKeyRead | null>(null);

  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => listAgentApiKeys(workspaceId, agent.id, signal),
    { parse: ApiKeyReadArraySchema, intervalMs: POLL_MS, queryKey, auth }
  );

  const {
    mutate: mint,
    isMutating,
    error: mintError,
  } = useMutationWithRefetch(
    (body: AgentApiKeyCreate) => createAgentApiKey(workspaceId, agent.id, body),
    queryKey
  );

  const {
    mutate: revoke,
    isMutating: isRevoking,
    error: revokeError,
  } = useMutationWithRefetch(
    (keyId: string) => revokeAgentApiKey(workspaceId, agent.id, keyId),
    queryKey
  );

  const canSubmit = name.trim() !== '' && scopes.length > 0 && !isMutating;

  const toggleScope = (value: ApiKeyScope): void => {
    setScopes((current) =>
      current.includes(value)
        ? current.filter((item) => item !== value)
        : [...current, value]
    );
  };

  const onSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    if (!canSubmit) return;
    const parsed = parseExpiryDays(expiry);
    if (!parsed.ok) {
      setExpiryError(parsed.message);
      return;
    }
    setExpiryError(null);
    void mint({
      name: name.trim(),
      scopes: [...scopes],
      ...(parsed.days === undefined ? {} : { expires_in_days: parsed.days }),
    })
      .then((result) => {
        setMinted(result);
        setName('');
        setScopes([...DEFAULT_SCOPES]);
        setExpiry('');
      })
      .catch(() => undefined);
  };

  const confirmRevoke = (): void => {
    if (revoking === null) return;
    void revoke(revoking.key_id)
      .then(() => {
        setRevoking(null);
      })
      .catch(() => undefined);
  };

  const keys = data ?? [];
  const idPrefix = `agent-${agent.id}-key`;

  return (
    <div className="space-y-4">
      <h4 className="text-sm font-medium">API keys</h4>
      <p className="text-xs text-text-muted">
        A key minted here acts as {agent.name}, not as you. What it writes is
        attributed to the agent, and it stops working when the agent is
        suspended or deactivated.
      </p>

      {error !== null && (
        <ErrorAlert
          message={errorMessage(error, 'Could not load the agent keys.')}
        />
      )}
      {revokeError !== null && revoking === null && (
        <ErrorAlert
          message={errorMessage(revokeError, 'Could not revoke that key.')}
        />
      )}

      {minted !== null && (
        <OneTimeSecretNotice
          message={`This is the only time the key for ${minted.name} is shown, and you won't see it again. Copy it now. It is stored as a hash, so a lost key has to be revoked and minted afresh.`}
          values={[{ value: minted.secret, copyLabel: 'Copy key' }]}
          onDismiss={() => {
            setMinted(null);
          }}
        />
      )}

      {isLoading && data === undefined ? (
        <Spinner />
      ) : keys.length === 0 ? (
        <p className="text-sm text-text-muted">This agent has no keys yet.</p>
      ) : (
        <ul
          aria-label={`Keys for ${agent.name}`}
          className="divide-y divide-line rounded-md border border-line"
        >
          {keys.map((item) => {
            const state = keyStateLabel(item);
            return (
              <li
                key={item.key_id}
                className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-3 px-3 py-2"
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-sm font-medium">
                      {item.name}
                    </span>
                    <span className="font-mono text-xs text-text-faint">
                      {item.prefix}
                    </span>
                  </div>
                  <p className="truncate text-xs text-text-muted">
                    {item.scopes.join(', ')}
                  </p>
                  <p className="text-xs text-text-faint">
                    Created {dateLabel(item.created_at)}, last used{' '}
                    {dateLabel(item.last_used_at)}, expires{' '}
                    {item.expires_at === null
                      ? 'never'
                      : dateLabel(item.expires_at)}
                  </p>
                </div>
                <Badge tone={stateTone(state)}>{state}</Badge>
                <div className="flex w-16 justify-end">
                  {item.revoked_at === null && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => {
                        setRevoking(item);
                      }}
                    >
                      Revoke
                    </Button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}

      <form
        className="space-y-4 rounded-md border border-line p-4"
        onSubmit={onSubmit}
      >
        <h5 className="text-sm font-medium">Mint a key</h5>

        {mintError !== null && (
          <ErrorAlert
            message={errorMessage(mintError, 'Could not mint the key.')}
          />
        )}
        <ErrorAlert message={expiryError} />

        <div className="max-w-md space-y-4">
          <Field
            id={`${idPrefix}-name`}
            label="Key name"
            value={name}
            autoComplete="off"
            onChange={(event) => {
              setName(event.target.value);
            }}
          />

          <fieldset className="space-y-2">
            <legend className="mb-1 text-xs font-medium text-text-muted">
              Scopes
            </legend>
            <div className="grid gap-2 sm:grid-cols-3">
              {API_KEY_SCOPES.map((value) => (
                <Checkbox
                  key={value}
                  label={value}
                  checked={scopes.includes(value)}
                  onChange={() => {
                    toggleScope(value);
                  }}
                />
              ))}
            </div>
          </fieldset>

          <Field
            id={`${idPrefix}-expiry`}
            label={`Expires in days, ${String(MIN_EXPIRY_DAYS)} to ${String(MAX_EXPIRY_DAYS)}, blank for never`}
            type="number"
            min={MIN_EXPIRY_DAYS}
            max={MAX_EXPIRY_DAYS}
            value={expiry}
            autoComplete="off"
            className="w-40"
            onChange={(event) => {
              setExpiry(event.target.value);
            }}
          />
        </div>

        <Button type="submit" variant="primary" disabled={!canSubmit}>
          {isMutating ? 'Minting' : 'Mint key'}
        </Button>
      </form>

      <Dialog
        open={revoking !== null}
        onClose={() => {
          setRevoking(null);
        }}
        title="Revoke this key?"
        size="sm"
      >
        <div className="space-y-4">
          <p className="text-sm text-text-muted">
            Anything using {revoking?.name ?? 'this key'} stops working at once.
            A revoked key cannot be restored.
          </p>
          {revokeError !== null && (
            <ErrorAlert
              message={errorMessage(revokeError, 'Could not revoke that key.')}
            />
          )}
          <div className="flex justify-end gap-2">
            <Button
              variant="ghost"
              onClick={() => {
                setRevoking(null);
              }}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={isRevoking}
              onClick={confirmRevoke}
            >
              {isRevoking ? 'Revoking' : 'Revoke key'}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
};

export default AgentKeysPanel;
