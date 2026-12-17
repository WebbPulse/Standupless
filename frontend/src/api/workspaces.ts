/**
 * The workspace routes: the tenant root, its members and its invites. Every
 * list read unwraps the plural envelope the contract fixes, answering an empty
 * list rather than throwing when the array is missing, so a malformed body
 * cannot blank a page.
 */

import type {
  PolledQueryContext,
  PolledResponse,
} from '@webbpulse/api-client/react';
import apiClient from './client';
import { conditionalGet, type ReadContext } from './conditional';
import type {
  ApprovedDomainListRead,
  ApprovedDomainRead,
  AuditLogFilters,
  AuditLogRead,
  AuthPolicyRead,
  AuthPolicyUpdate,
  InviteCreate,
  InviteCreatedRead,
  InviteLinkCreated,
  InviteLinkPreview,
  InviteLinkRead,
  InviteListRead,
  InviteRead,
  JoinableWorkspaceListRead,
  JoinableWorkspaceRead,
  MemberBulkRead,
  MemberBulkUpdate,
  MemberListRead,
  MemberRead,
  MemberStatus,
  MemberUpdate,
  ScimSettingsRead,
  ScimTokenCreated,
  SlugAvailabilityRead,
  SsoConnectionUpdate,
  SsoDomainRead,
  SsoJoinRead,
  SsoSettingsRead,
  UserStatusUpdate,
  WorkspaceCreate,
  WorkspaceDeletionRequest,
  WorkspaceListRead,
  WorkspaceRead,
  WorkspaceUpdate,
} from '../types/Api';
import {
  ApprovedDomainListReadSchema,
  ApprovedDomainReadSchema,
  AuditLogReadSchema,
  AuthPolicyReadSchema,
  InviteCreatedSchema,
  InviteLinkCreatedSchema,
  InviteLinkPreviewSchema,
  InviteLinkReadSchema,
  InviteListReadSchema,
  JoinableWorkspaceListReadSchema,
  MemberBulkReadSchema,
  MemberListReadSchema,
  MemberReadSchema,
  ScimSettingsReadSchema,
  ScimTokenCreatedSchema,
  SlugAvailabilityReadSchema,
  SsoDomainReadSchema,
  SsoJoinReadSchema,
  SsoSettingsReadSchema,
  WorkspaceListReadSchema,
  WorkspaceReadSchema,
} from './schemas.generated';

/** The route the workspace list is read from. */
export const WORKSPACES_PATH = '/workspaces';

/** The route an invite is redeemed at. */
export const INVITE_ACCEPT_PATH = '/invites/accept';

/** The routes a reusable invite link is previewed and joined through. */
export const INVITE_LINK_PREVIEW_PATH = '/invites/link/preview';
export const INVITE_LINK_JOIN_PATH = '/invites/link/join';

/** The route one workspace is read from. */
export const workspacePath = (workspaceId: string): string =>
  `${WORKSPACES_PATH}/${workspaceId}`;

/** The route a workspace's deletion is scheduled and cancelled through. */
export const workspaceDeletionPath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/deletion`;

/** The route a workspace's members are read from. */
export const membersPath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/members`;

/** The route a workspace's authentication policy is read and set through. */
export const authPolicyPath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/auth-policy`;

/** The route a workspace's approved email domains are read and added through. */
export const approvedDomainsPath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/approved-domains`;

/** The route one approved email domain is removed through. */
export const approvedDomainPath = (
  workspaceId: string,
  domain: string
): string =>
  `${approvedDomainsPath(workspaceId)}/${encodeURIComponent(domain)}`;

/** The route a workspace is joined through by an approved email domain. */
export const joinWorkspacePath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/join`;

/** The route a workspace's single sign-on settings are read from. */
export const ssoPath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/sso`;

/** The route one single sign-on domain is verified and removed through. */
export const ssoDomainPath = (workspaceId: string, domain: string): string =>
  `${ssoPath(workspaceId)}/domains/${encodeURIComponent(domain)}`;

/** The route a single sign-on session joins the workspace that owns its connection. */
export const SSO_JOIN_PATH = '/workspaces/sso/join';

/** The route the workspaces the caller may join by email domain are read from. */
export const JOINABLE_WORKSPACES_PATH = '/workspaces/joinable';

/** The route a workspace's audit log is read from. */
export const auditLogPath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/audit-log`;

/** The route a workspace's invites are read from. */
export const invitesPath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/invites`;

const signalOptions = (
  signal?: AbortSignal
): { signal: AbortSignal } | undefined =>
  signal === undefined ? undefined : { signal };

type AuditQuery = Record<string, string | number | undefined>;

/** The set filters as a query, leaving out the empty ones so the server sees no blank filter. */
const auditQuery = (filters: AuditLogFilters): AuditQuery => {
  const query: AuditQuery = {};
  for (const [key, value] of Object.entries(filters)) {
    if (typeof value === 'string' && value !== '') query[key] = value;
  }
  return query;
};

/**
 * Reads one page of a workspace's audit log, newest first. Owner or admin only;
 * a plan without the audit log answers `available: false` and no events.
 */
export const listAuditLog = async (
  workspaceId: string,
  filters: AuditLogFilters,
  cursor?: string,
  signal?: AbortSignal
): Promise<AuditLogRead> => {
  const query = auditQuery(filters);
  if (cursor !== undefined) query['cursor'] = cursor;
  const response = await apiClient.get<AuditLogRead>(
    auditLogPath(workspaceId),
    {
      ...(signal === undefined ? { query } : { query, signal }),
      parse: AuditLogReadSchema,
    }
  );
  return {
    ...response.data,
    events: Array.isArray(response.data?.events) ? response.data.events : [],
    event_types: Array.isArray(response.data?.event_types)
      ? response.data.event_types
      : [],
  };
};

/** The CSV of every audit event the filters select, as the server writes it. */
export const exportAuditLogCsv = async (
  workspaceId: string,
  filters: AuditLogFilters
): Promise<string> => {
  const response = await apiClient.get(`${auditLogPath(workspaceId)}/export`, {
    query: auditQuery(filters),
  });
  return typeof response.data === 'string' ? response.data : '';
};

/** Reads a workspace's authentication policy. Owner or admin only. */
export const getAuthPolicy = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<AuthPolicyRead> => {
  const response = await apiClient.get<AuthPolicyRead>(
    authPolicyPath(workspaceId),
    { ...signalOptions(signal), parse: AuthPolicyReadSchema }
  );
  return response.data;
};

/**
 * Changes the workspace's authentication policy: whether a second factor is
 * required and which sign-in methods are allowed. Tightening it needs the
 * Business plan, and the caller's own session must still meet the result.
 */
export const updateAuthPolicy = async (
  workspaceId: string,
  body: AuthPolicyUpdate
): Promise<AuthPolicyRead> => {
  const response = await apiClient.put<AuthPolicyRead>(
    authPolicyPath(workspaceId),
    body,
    { parse: AuthPolicyReadSchema }
  );
  return response.data;
};

/** Lists a workspace's approved email domains. Owner or admin only. */
export const listApprovedDomains = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<ApprovedDomainRead[]> => {
  const response = await apiClient.get<ApprovedDomainListRead>(
    approvedDomainsPath(workspaceId),
    { ...signalOptions(signal), parse: ApprovedDomainListReadSchema }
  );
  const body = response.data;
  return Array.isArray(body?.domains) ? body.domains : [];
};

/**
 * Approves an email domain, so verified addresses on it may join without an
 * invite. It must be the caller's own verified domain and not a public provider.
 */
export const addApprovedDomain = async (
  workspaceId: string,
  domain: string
): Promise<ApprovedDomainRead> => {
  const response = await apiClient.post<ApprovedDomainRead>(
    approvedDomainsPath(workspaceId),
    { domain },
    { parse: ApprovedDomainReadSchema }
  );
  return response.data;
};

/** Stops approving an email domain. People who joined through it stay. */
export const removeApprovedDomain = async (
  workspaceId: string,
  domain: string
): Promise<void> => {
  await apiClient.delete(approvedDomainPath(workspaceId, domain));
};

/** Reads a workspace's single sign-on domains, connection and requirement. */
export const getSsoSettings = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<SsoSettingsRead> => {
  const response = await apiClient.get<SsoSettingsRead>(ssoPath(workspaceId), {
    ...signalOptions(signal),
    parse: SsoSettingsReadSchema,
  });
  return response.data;
};

/** Adds an email domain to prove for single sign-on, answering its TXT record. */
export const addSsoDomain = async (
  workspaceId: string,
  domain: string
): Promise<SsoDomainRead> => {
  const response = await apiClient.post<SsoDomainRead>(
    `${ssoPath(workspaceId)}/domains`,
    { domain },
    { parse: SsoDomainReadSchema }
  );
  return response.data;
};

/** Checks a single sign-on domain's TXT record and marks it verified when it matches. */
export const verifySsoDomain = async (
  workspaceId: string,
  domain: string
): Promise<SsoDomainRead> => {
  const response = await apiClient.post<SsoDomainRead>(
    `${ssoDomainPath(workspaceId, domain)}/verify`,
    undefined,
    { parse: SsoDomainReadSchema }
  );
  return response.data;
};

/** Removes a single sign-on domain. */
export const removeSsoDomain = async (
  workspaceId: string,
  domain: string
): Promise<void> => {
  await apiClient.delete(ssoDomainPath(workspaceId, domain));
};

/** Saves the workspace's single sign-on connection, answering the new settings. */
export const saveSsoConnection = async (
  workspaceId: string,
  body: SsoConnectionUpdate
): Promise<SsoSettingsRead> => {
  const response = await apiClient.put<SsoSettingsRead>(
    `${ssoPath(workspaceId)}/connection`,
    body,
    { parse: SsoSettingsReadSchema }
  );
  return response.data;
};

/** Removes the workspace's single sign-on connection. */
export const removeSsoConnection = async (
  workspaceId: string
): Promise<void> => {
  await apiClient.delete(`${ssoPath(workspaceId)}/connection`);
};

/**
 * Records that the caller's own session finished a test sign-in through the
 * workspace's connection, answering the new settings.
 */
export const recordSsoTestResult = async (
  workspaceId: string
): Promise<SsoSettingsRead> => {
  const response = await apiClient.post<SsoSettingsRead>(
    `${ssoPath(workspaceId)}/connection/test-result`,
    undefined,
    { parse: SsoSettingsReadSchema }
  );
  return response.data;
};

/** Reads the SCIM base URL and the workspace's live SCIM tokens. */
export const getScimSettings = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<ScimSettingsRead> => {
  const response = await apiClient.get<ScimSettingsRead>(
    `${ssoPath(workspaceId)}/scim`,
    { ...signalOptions(signal), parse: ScimSettingsReadSchema }
  );
  return response.data;
};

/** Mints a SCIM token, answering its secret this one time. */
export const createScimToken = async (
  workspaceId: string,
  name: string
): Promise<ScimTokenCreated> => {
  const response = await apiClient.post<ScimTokenCreated>(
    `${ssoPath(workspaceId)}/scim/tokens`,
    { name },
    { parse: ScimTokenCreatedSchema }
  );
  return response.data;
};

/** Revokes one SCIM token, which stops the directory that holds it. */
export const revokeScimToken = async (
  workspaceId: string,
  keyId: string
): Promise<void> => {
  await apiClient.delete(
    `${ssoPath(workspaceId)}/scim/tokens/${encodeURIComponent(keyId)}`
  );
};

/** Turns the single sign-on requirement on or off, answering the new settings. */
export const updateSsoPolicy = async (
  workspaceId: string,
  requireSso: boolean
): Promise<SsoSettingsRead> => {
  const response = await apiClient.put<SsoSettingsRead>(
    `${ssoPath(workspaceId)}/policy`,
    { require_sso: requireSso },
    { parse: SsoSettingsReadSchema }
  );
  return response.data;
};

/**
 * Joins, or finds, the workspace whose connection the caller's single sign-on
 * session came through.
 */
export const joinSsoWorkspace = async (): Promise<SsoJoinRead> => {
  const response = await apiClient.post<SsoJoinRead>(SSO_JOIN_PATH, undefined, {
    parse: SsoJoinReadSchema,
  });
  return response.data;
};

/** Lists the workspaces the caller's verified email domain lets them join. */
export const listJoinableWorkspaces = async (
  signal?: AbortSignal
): Promise<JoinableWorkspaceRead[]> => {
  const response = await apiClient.get<JoinableWorkspaceListRead>(
    JOINABLE_WORKSPACES_PATH,
    { ...signalOptions(signal), parse: JoinableWorkspaceListReadSchema }
  );
  const body = response.data;
  return Array.isArray(body?.workspaces) ? body.workspaces : [];
};

/** Joins a workspace as a member through an approved email domain. */
export const joinWorkspace = async (
  workspaceId: string
): Promise<MemberRead> => {
  const response = await apiClient.post<MemberRead>(
    joinWorkspacePath(workspaceId),
    undefined,
    { parse: MemberReadSchema }
  );
  return response.data;
};

/** Lists the caller's workspaces, reading the items out of the envelope. */
export const listWorkspaces = async (
  signal?: AbortSignal
): Promise<WorkspaceRead[]> => {
  const response = await apiClient.get<WorkspaceListRead>(WORKSPACES_PATH, {
    ...signalOptions(signal),
    parse: WorkspaceListReadSchema,
  });
  const body = response.data;
  return Array.isArray(body?.workspaces) ? body.workspaces : [];
};

/** Creates a workspace. The caller becomes its owner. */
export const createWorkspace = async (
  body: WorkspaceCreate
): Promise<WorkspaceRead> => {
  const response = await apiClient.post<WorkspaceRead>(WORKSPACES_PATH, body, {
    parse: WorkspaceReadSchema,
  });
  return response.data;
};

/** Reads one workspace. */
export const getWorkspace = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<WorkspaceRead> => {
  const response = await apiClient.get<WorkspaceRead>(
    workspacePath(workspaceId),
    { ...signalOptions(signal), parse: WorkspaceReadSchema }
  );
  return response.data;
};

/** Renames a workspace. */
export const updateWorkspace = async (
  workspaceId: string,
  body: WorkspaceUpdate
): Promise<WorkspaceRead> => {
  const response = await apiClient.patch<WorkspaceRead>(
    workspacePath(workspaceId),
    body,
    { parse: WorkspaceReadSchema }
  );
  return response.data;
};

/** The slug availability path the workspace URL field checks as an admin types. */
export const slugAvailabilityPath = (workspaceId: string): string =>
  `${workspacePath(workspaceId)}/slug-availability`;

/**
 * Asks whether the workspace could move to `slug`, answering why not when it
 * cannot, so the URL field can say so before the admin saves.
 */
export const checkSlugAvailability = async (
  workspaceId: string,
  slug: string,
  signal?: AbortSignal
): Promise<SlugAvailabilityRead> => {
  const response = await apiClient.get<SlugAvailabilityRead>(
    slugAvailabilityPath(workspaceId),
    {
      ...(signal === undefined
        ? { query: { slug } }
        : { query: { slug }, signal }),
      parse: SlugAvailabilityReadSchema,
    }
  );
  return response.data;
};

/**
 * Schedules a workspace's permanent deletion at the end of its grace period.
 * Owner or admin only, and the name has to be typed out again. Asking twice
 * keeps the first date.
 */
export const scheduleWorkspaceDeletion = async (
  workspaceId: string,
  body: WorkspaceDeletionRequest
): Promise<WorkspaceRead> => {
  const response = await apiClient.post<WorkspaceRead>(
    workspaceDeletionPath(workspaceId),
    body,
    { parse: WorkspaceReadSchema }
  );
  return response.data;
};

/** Cancels a scheduled workspace deletion. Cancelling twice is a no-op. */
export const cancelWorkspaceDeletion = async (
  workspaceId: string
): Promise<WorkspaceRead> => {
  const response = await apiClient.delete<WorkspaceRead>(
    workspaceDeletionPath(workspaceId),
    { parse: WorkspaceReadSchema }
  );
  return response.data;
};

/**
 * Lists a workspace's members. Handed a polled query's context, the read is
 * conditional on the held ETag.
 */
export function listMembers(
  workspaceId: string,
  signal?: AbortSignal
): Promise<MemberRead[]>;
export function listMembers(
  workspaceId: string,
  context: PolledQueryContext
): Promise<PolledResponse<MemberRead[] | undefined>>;
export function listMembers(
  workspaceId: string,
  context?: ReadContext
): Promise<MemberRead[] | PolledResponse<MemberRead[] | undefined>> {
  return conditionalGet<MemberListRead, MemberRead[]>(
    membersPath(workspaceId),
    MemberListReadSchema,
    signalOptions,
    context,
    (body) => (Array.isArray(body?.members) ? body.members : [])
  );
}

/**
 * Lists a workspace's members with the given statuses, which the route reads
 * as any of. Pending invites answer only to an admin. Handed a polled query's
 * context, the read is conditional on the held ETag.
 */
export const listMemberDirectory = (
  workspaceId: string,
  statuses: readonly MemberStatus[],
  context: PolledQueryContext
): Promise<MemberRead[] | PolledResponse<MemberRead[] | undefined>> =>
  conditionalGet<MemberListRead, MemberRead[]>(
    membersPath(workspaceId),
    MemberListReadSchema,
    (signal) => ({
      query: { status: [...statuses] },
      ...(signal === undefined ? {} : { signal }),
    }),
    context,
    (body) => (Array.isArray(body?.members) ? body.members : [])
  );

/** Suspends a member, who keeps their role and teams but loses access at once. */
export const suspendMember = async (
  workspaceId: string,
  userId: string
): Promise<MemberRead> => {
  const response = await apiClient.post<MemberRead>(
    `${membersPath(workspaceId)}/${userId}/suspend`,
    undefined,
    { parse: MemberReadSchema }
  );
  return response.data;
};

/** Applies one action to several members in one request, answering what happened to each. */
export const bulkUpdateMembers = async (
  workspaceId: string,
  payload: MemberBulkUpdate
): Promise<MemberBulkRead> => {
  const response = await apiClient.post<MemberBulkRead>(
    `${membersPath(workspaceId)}/bulk`,
    payload,
    { parse: MemberBulkReadSchema }
  );
  return response.data;
};

/** Reactivates a suspended member with the role and teams they held. */
export const reactivateMember = async (
  workspaceId: string,
  userId: string
): Promise<MemberRead> => {
  const response = await apiClient.post<MemberRead>(
    `${membersPath(workspaceId)}/${userId}/reactivate`,
    undefined,
    { parse: MemberReadSchema }
  );
  return response.data;
};

/** Changes one member's role. */
export const updateMember = async (
  workspaceId: string,
  userId: string,
  body: MemberUpdate
): Promise<MemberRead> => {
  const response = await apiClient.patch<MemberRead>(
    `${membersPath(workspaceId)}/${userId}`,
    body,
    { parse: MemberReadSchema }
  );
  return response.data;
};

/** Removes one member. The API refuses to remove the last owner. */
/** The route the caller's own status in a workspace is set and cleared at. */
export const myStatusPath = (workspaceId: string): string =>
  `${membersPath(workspaceId)}/me/status`;

/** Sets the caller's own status in a workspace, answering their member row. */
export const setMyStatus = async (
  workspaceId: string,
  body: UserStatusUpdate
): Promise<MemberRead> => {
  const response = await apiClient.put<MemberRead>(
    myStatusPath(workspaceId),
    body,
    { parse: MemberReadSchema }
  );
  return response.data;
};

/** Clears the caller's own status in a workspace, answering their member row. */
export const clearMyStatus = async (
  workspaceId: string
): Promise<MemberRead> => {
  const response = await apiClient.delete<MemberRead>(
    myStatusPath(workspaceId),
    { parse: MemberReadSchema }
  );
  return response.data;
};

export const removeMember = async (
  workspaceId: string,
  userId: string
): Promise<void> => {
  await apiClient.delete(`${membersPath(workspaceId)}/${userId}`);
};

/** Lists a workspace's outstanding invites. */
export const listInvites = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<InviteRead[]> => {
  const response = await apiClient.get<InviteListRead>(
    invitesPath(workspaceId),
    { ...signalOptions(signal), parse: InviteListReadSchema }
  );
  const body = response.data;
  return Array.isArray(body?.invites) ? body.invites : [];
};

/**
 * Creates an invite. The response carries the token once and it is never
 * readable again, so the caller must surface it immediately.
 */
export const createInvite = async (
  workspaceId: string,
  body: InviteCreate
): Promise<InviteCreatedRead> => {
  const response = await apiClient.post<InviteCreatedRead>(
    invitesPath(workspaceId),
    body,
    { parse: InviteCreatedSchema }
  );
  return response.data;
};

/** Revokes an outstanding invite. */
export const revokeInvite = async (
  workspaceId: string,
  inviteId: string
): Promise<void> => {
  await apiClient.delete(`${invitesPath(workspaceId)}/${inviteId}`);
};

/** Redeems an invite token. Idempotent for a user who is already a member. */
export const acceptInvite = async (token: string): Promise<MemberRead> => {
  const response = await apiClient.post<MemberRead>(
    INVITE_ACCEPT_PATH,
    {
      token,
    },
    { parse: MemberReadSchema }
  );
  return response.data;
};

/** The path of a workspace's reusable invite link. */
const inviteLinkPath = (workspaceId: string): string =>
  `/workspaces/${workspaceId}/invite-link`;

/** Reads whether the workspace's invite link is on. The token is never returned here. */
export const getInviteLink = async (
  workspaceId: string,
  signal?: AbortSignal
): Promise<InviteLinkRead> => {
  const response = await apiClient.get<InviteLinkRead>(
    inviteLinkPath(workspaceId),
    { ...signalOptions(signal), parse: InviteLinkReadSchema }
  );
  return response.data;
};

/**
 * Enables the invite link, or resets it so the old link stops working. The
 * response carries the token once, so the caller must surface it immediately.
 */
export const resetInviteLink = async (
  workspaceId: string
): Promise<InviteLinkCreated> => {
  const response = await apiClient.post<InviteLinkCreated>(
    inviteLinkPath(workspaceId),
    undefined,
    { parse: InviteLinkCreatedSchema }
  );
  return response.data;
};

/** Disables the invite link. People who joined through it stay members. */
export const disableInviteLink = async (workspaceId: string): Promise<void> => {
  await apiClient.delete(inviteLinkPath(workspaceId));
};

/** Names the workspace an invite link joins, for the join page. */
export const previewInviteLink = async (
  token: string
): Promise<InviteLinkPreview> => {
  const response = await apiClient.post<InviteLinkPreview>(
    INVITE_LINK_PREVIEW_PATH,
    { token },
    { parse: InviteLinkPreviewSchema }
  );
  return response.data;
};

/** Joins a workspace as a member through its invite link. Idempotent for a member. */
export const joinInviteLink = async (token: string): Promise<MemberRead> => {
  const response = await apiClient.post<MemberRead>(
    INVITE_LINK_JOIN_PATH,
    {
      token,
    },
    { parse: MemberReadSchema }
  );
  return response.data;
};
