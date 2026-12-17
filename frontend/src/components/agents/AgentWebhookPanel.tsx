/**
 * Where one agent hears about its sessions: the https URL Standupless sends a
 * signed `AgentSessionEvent` to when a session is opened for the agent or a
 * person prompts it.
 *
 * The signing secret comes back only from setting the webhook up and from
 * rotating it, so it is held in state and shown through the shared one-time
 * secret notice until dismissed. The webhook can be turned off without losing
 * its URL or secret, and deleted outright.
 */

import type React from 'react';
import { useState } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import {
  useMutationWithRefetch,
  usePolledQuery,
} from '@webbpulse/api-client/react';
import {
  deleteAgentWebhook,
  getAgentWebhook,
  rotateAgentWebhookSecret,
  saveAgentWebhook,
} from '../../api/agents';
import { dateLabel } from '../../lib/accessDisplay';
import { errorMessage } from '../../lib/errors';
import { agentWebhookKey } from '../../lib/queryKeys';
import type {
  AgentRead,
  AgentWebhookRead,
  AgentWebhookWrite,
} from '../../types/Api';
import { ErrorAlert } from '../ui/alert';
import Badge from '../ui/badge';
import Button from '../ui/button';
import Dialog from '../ui/dialog';
import Field from '../ui/field';
import OneTimeSecretNotice from '../ui/one-time-secret';
import Spinner from '../ui/spinner';
import { AgentWebhookReadNullableSchema } from '../../api/derivedSchemas';

/** Props for AgentWebhookPanel: the workspace and the agent whose webhook is shown. */
export interface AgentWebhookPanelProps {
  workspaceId: string;
  agent: AgentRead;
}

/** How often the webhook is re-read while the panel is open. */
const POLL_MS = 60000;

/**
 * Whether a URL is one the server would take: https and parseable.
 *
 * @param value - The URL as typed.
 * @returns Whether it is a usable https URL.
 */
const isHttpsUrl = (value: string): boolean => {
  try {
    return new URL(value).protocol === 'https:';
  } catch {
    return false;
  }
};

/**
 * The line saying how the last delivery went.
 *
 * @param webhook - The webhook.
 * @returns The line.
 */
const deliveryLine = (webhook: AgentWebhookRead): string =>
  webhook.last_delivery_at === null
    ? 'Nothing delivered yet.'
    : `Last delivery ${dateLabel(webhook.last_delivery_at)}, status ${
        webhook.last_status === null ? 'none' : String(webhook.last_status)
      }.`;

/**
 * Sets up, changes, rotates, turns off and deletes one agent's webhook, and
 * shows a new signing secret once.
 *
 * @param props - The workspace id and the agent.
 * @returns The panel.
 */
export const AgentWebhookPanel: React.FC<AgentWebhookPanelProps> = ({
  workspaceId,
  agent,
}) => {
  const auth = useQueryAuth();
  const queryKey = agentWebhookKey(workspaceId, agent.id);
  const [url, setUrl] = useState<string | null>(null);
  const [urlError, setUrlError] = useState<string | null>(null);
  const [secret, setSecret] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);

  const { data, error, isLoading } = usePolledQuery(
    ({ signal }) => getAgentWebhook(workspaceId, agent.id, signal),
    {
      parse: AgentWebhookReadNullableSchema,
      intervalMs: POLL_MS,
      queryKey,
      auth,
    }
  );

  const {
    mutate: save,
    isMutating: isSaving,
    error: saveError,
  } = useMutationWithRefetch(
    (body: AgentWebhookWrite) => saveAgentWebhook(workspaceId, agent.id, body),
    queryKey
  );

  const {
    mutate: rotate,
    isMutating: isRotating,
    error: rotateError,
  } = useMutationWithRefetch(
    () => rotateAgentWebhookSecret(workspaceId, agent.id),
    queryKey
  );

  const {
    mutate: remove,
    isMutating: isDeleting,
    error: deleteError,
  } = useMutationWithRefetch(
    () => deleteAgentWebhook(workspaceId, agent.id),
    queryKey
  );

  const webhook = data ?? null;
  const shownUrl = url ?? webhook?.url ?? '';
  const idPrefix = `agent-${agent.id}-webhook`;

  /**
   * Keeps the secret from a response that carries one.
   *
   * @param result - The webhook a change answered with.
   */
  const keepSecret = (result: AgentWebhookRead): void => {
    if (result.secret !== null) setSecret(result.secret);
  };

  const onSubmit = (event: React.FormEvent): void => {
    event.preventDefault();
    const trimmed = shownUrl.trim();
    if (!isHttpsUrl(trimmed)) {
      setUrlError('Enter an https URL.');
      return;
    }
    setUrlError(null);
    void save({ url: trimmed })
      .then((result) => {
        keepSecret(result);
        setUrl(null);
      })
      .catch(() => undefined);
  };

  const toggleEnabled = (): void => {
    if (webhook === null) return;
    void save({ enabled: !webhook.enabled }).catch(() => undefined);
  };

  const onRotate = (): void => {
    void rotate()
      .then(keepSecret)
      .catch(() => undefined);
  };

  const confirmDelete = (): void => {
    void remove()
      .then(() => {
        setDeleting(false);
        setSecret(null);
        setUrl(null);
      })
      .catch(() => undefined);
  };

  const unchanged = webhook !== null && shownUrl.trim() === webhook.url;

  return (
    <div className="space-y-4">
      <h4 className="text-sm font-medium">Webhook</h4>
      <p className="text-xs text-text-muted">
        Standupless sends {agent.name} a signed AgentSessionEvent here when a
        session is opened for it or a person prompts it. Verify each delivery
        with the signing secret.
      </p>

      {error !== null && (
        <ErrorAlert
          message={errorMessage(error, 'Could not load the webhook.')}
        />
      )}
      {saveError !== null && (
        <ErrorAlert
          message={errorMessage(saveError, 'Could not save the webhook.')}
        />
      )}
      {rotateError !== null && (
        <ErrorAlert
          message={errorMessage(rotateError, 'Could not rotate the secret.')}
        />
      )}

      {secret !== null && (
        <OneTimeSecretNotice
          message={`This is the only time the signing secret for ${agent.name} is shown, and you won't see it again. Copy it now. A lost secret has to be rotated.`}
          values={[{ value: secret, copyLabel: 'Copy secret' }]}
          onDismiss={() => {
            setSecret(null);
          }}
        />
      )}

      {isLoading && data === undefined ? (
        <Spinner />
      ) : (
        <>
          {webhook !== null && (
            <div className="space-y-1 rounded-md border border-line px-3 py-2">
              <div className="flex items-center gap-2">
                <Badge tone={webhook.enabled ? 'success' : 'warning'}>
                  {webhook.enabled ? 'Enabled' : 'Disabled'}
                </Badge>
                <span className="font-mono text-xs text-text-faint">
                  Secret ending {webhook.secret_hint}
                </span>
              </div>
              <p className="text-xs text-text-muted">{deliveryLine(webhook)}</p>
              {webhook.disabled_reason !== null && (
                <p className="text-xs text-text-muted">
                  {webhook.disabled_reason}
                </p>
              )}
            </div>
          )}

          <form className="space-y-4" onSubmit={onSubmit}>
            <ErrorAlert message={urlError} />
            <div className="max-w-md">
              <Field
                id={`${idPrefix}-url`}
                label="Webhook URL"
                type="url"
                value={shownUrl}
                autoComplete="off"
                placeholder="https://"
                onChange={(event) => {
                  setUrl(event.target.value);
                }}
              />
            </div>
            <div className="flex flex-wrap gap-2">
              <Button
                type="submit"
                variant="primary"
                disabled={isSaving || shownUrl.trim() === '' || unchanged}
              >
                {webhook === null ? 'Set up webhook' : 'Save URL'}
              </Button>
              {webhook !== null && (
                <>
                  <Button
                    variant="ghost"
                    disabled={isSaving}
                    onClick={toggleEnabled}
                  >
                    {webhook.enabled ? 'Disable' : 'Enable'}
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={isRotating}
                    onClick={onRotate}
                  >
                    {isRotating ? 'Rotating' : 'Rotate secret'}
                  </Button>
                  <Button
                    variant="ghost"
                    onClick={() => {
                      setDeleting(true);
                    }}
                  >
                    Delete webhook
                  </Button>
                </>
              )}
            </div>
          </form>
        </>
      )}

      <Dialog
        open={deleting}
        onClose={() => {
          setDeleting(false);
        }}
        title="Delete this webhook?"
        size="sm"
      >
        <div className="space-y-4">
          <p className="text-sm text-text-muted">
            {agent.name} stops hearing about its sessions until a webhook is set
            up again, with a new secret.
          </p>
          {deleteError !== null && (
            <ErrorAlert
              message={errorMessage(
                deleteError,
                'Could not delete the webhook.'
              )}
            />
          )}
          <div className="flex justify-end gap-2">
            <Button
              variant="ghost"
              onClick={() => {
                setDeleting(false);
              }}
            >
              Cancel
            </Button>
            <Button
              variant="danger"
              disabled={isDeleting}
              onClick={confirmDelete}
            >
              {isDeleting ? 'Deleting' : 'Delete'}
            </Button>
          </div>
        </div>
      </Dialog>
    </div>
  );
};

export default AgentWebhookPanel;
