/**
 * The alert integration routes: the named API keys a monitoring service sends a
 * team's alerts with, and the escalation policy each severity starts. Any team
 * member keeps them. Only create and rotate answer with the key itself.
 */

import apiClient, { type RequestOptions } from './client';
import {
  IntegrationListReadSchema,
  IntegrationReadSchema,
  IntegrationWithSecretSchema,
} from './schemas.generated';
import type {
  AlertIntegrationBody,
  AlertIntegrationListRead,
  AlertIntegrationRead,
  AlertIntegrationWithSecret,
} from '../types/Api';

/**
 * The route a team's alert integrations are listed on and added to.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @returns The path.
 */
export const alertIntegrationsPath = (
  workspaceId: string,
  teamId: string
): string => `/workspaces/${workspaceId}/teams/${teamId}/alert-integrations`;

/**
 * The route one alert integration is patched and deleted on.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param integrationId - The integration.
 * @returns The path.
 */
export const alertIntegrationPath = (
  workspaceId: string,
  teamId: string,
  integrationId: string
): string => `${alertIntegrationsPath(workspaceId, teamId)}/${integrationId}`;

/**
 * Lists a team's alert integrations, without their keys.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param signal - Aborts the read.
 * @returns The integrations.
 */
export const listAlertIntegrations = async (
  workspaceId: string,
  teamId: string,
  signal?: AbortSignal
): Promise<AlertIntegrationListRead> => {
  const options: RequestOptions = signal === undefined ? {} : { signal };
  const response = await apiClient.get<AlertIntegrationListRead>(
    alertIntegrationsPath(workspaceId, teamId),
    { ...options, parse: IntegrationListReadSchema }
  );
  return response.data;
};

/**
 * Creates an alert integration and its key.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param body - The integration's fields.
 * @returns The integration with its key, which no later read returns.
 */
export const createAlertIntegration = async (
  workspaceId: string,
  teamId: string,
  body: AlertIntegrationBody
): Promise<AlertIntegrationWithSecret> => {
  const response = await apiClient.post<AlertIntegrationWithSecret>(
    alertIntegrationsPath(workspaceId, teamId),
    body,
    { parse: IntegrationWithSecretSchema }
  );
  return response.data;
};

/**
 * Changes an alert integration; its routes are replaced whole and its key
 * stays.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param integrationId - The integration.
 * @param body - The integration's fields.
 * @returns The stored integration.
 */
export const updateAlertIntegration = async (
  workspaceId: string,
  teamId: string,
  integrationId: string,
  body: AlertIntegrationBody
): Promise<AlertIntegrationRead> => {
  const response = await apiClient.patch<AlertIntegrationRead>(
    alertIntegrationPath(workspaceId, teamId, integrationId),
    body,
    { parse: IntegrationReadSchema }
  );
  return response.data;
};

/**
 * Replaces an alert integration's key and revokes the old one.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param integrationId - The integration.
 * @returns The integration with its new key, which no later read returns.
 */
export const rotateAlertIntegrationKey = async (
  workspaceId: string,
  teamId: string,
  integrationId: string
): Promise<AlertIntegrationWithSecret> => {
  const response = await apiClient.post<AlertIntegrationWithSecret>(
    `${alertIntegrationPath(workspaceId, teamId, integrationId)}/rotate-key`,
    undefined,
    { parse: IntegrationWithSecretSchema }
  );
  return response.data;
};

/**
 * Deletes an alert integration and revokes its key; its alerts stay.
 *
 * @param workspaceId - The workspace.
 * @param teamId - The team.
 * @param integrationId - The integration.
 */
export const deleteAlertIntegration = async (
  workspaceId: string,
  teamId: string,
  integrationId: string
): Promise<void> => {
  await apiClient.delete(
    alertIntegrationPath(workspaceId, teamId, integrationId)
  );
};
