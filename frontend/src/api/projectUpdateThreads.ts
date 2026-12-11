/**
 * Replies and reactions on project and initiative updates. A thread hangs off
 * one update, so every route sits under the update's own path, which is the
 * project's or the initiative's, and a reaction names the reply it is on by
 * `comment_id` or leaves it out to react to the update itself.
 */

import apiClient from './client';
import type {
  ProjectUpdateCommentListRead,
  ProjectUpdateCommentRead,
  ProjectUpdateReactionWrite,
  ReactionGroup,
} from '../types/Api';
import {
  ProjectUpdateCommentListReadSchema,
  ProjectUpdateCommentReadSchema,
  ReactionGroupReadSchema,
} from './schemas.generated';

/** What an update with a thread is about: a project or an initiative, by id. */
export interface UpdateParent {
  kind: 'project' | 'initiative';
  id: string;
}

/**
 * The route one update lives at. Built here rather than imported from the
 * planning module, so a test that mocks that module whole still reaches these.
 */
const statusUpdatePath = (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string
): string =>
  `/workspaces/${workspaceId}/${parent.kind}s/${parent.id}/updates/${updateId}`;

/** The route an update's replies are listed and posted through. */
export const projectUpdateCommentsPath = (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string
): string => `${statusUpdatePath(workspaceId, parent, updateId)}/comments`;

/** The route one reply is edited and deleted through. */
const projectUpdateCommentPath = (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string,
  commentId: string
): string =>
  `${projectUpdateCommentsPath(workspaceId, parent, updateId)}/${commentId}`;

/** The route reactions on an update and its replies are toggled through. */
const projectUpdateReactionsPath = (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string
): string => `${statusUpdatePath(workspaceId, parent, updateId)}/reactions`;

/** Lists every reply on one update, oldest first. */
export const listProjectUpdateComments = async (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string,
  signal?: AbortSignal
): Promise<ProjectUpdateCommentRead[]> => {
  const response = await apiClient.get<ProjectUpdateCommentListRead>(
    projectUpdateCommentsPath(workspaceId, parent, updateId),
    {
      ...(signal === undefined ? {} : { signal }),
      parse: ProjectUpdateCommentListReadSchema,
    }
  );
  const body = response.data;
  return Array.isArray(body?.comments) ? body.comments : [];
};

/** Replies on an update; its author, earlier repliers and anyone mentioned are told. */
export const createProjectUpdateComment = async (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string,
  body: string
): Promise<ProjectUpdateCommentRead> => {
  const response = await apiClient.post<ProjectUpdateCommentRead>(
    projectUpdateCommentsPath(workspaceId, parent, updateId),
    { body },
    { parse: ProjectUpdateCommentReadSchema }
  );
  return response.data;
};

/** Rewrites a reply, which its author or a moderator may do. */
export const updateProjectUpdateComment = async (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string,
  commentId: string,
  body: string
): Promise<ProjectUpdateCommentRead> => {
  const response = await apiClient.patch<ProjectUpdateCommentRead>(
    projectUpdateCommentPath(workspaceId, parent, updateId, commentId),
    { body },
    { parse: ProjectUpdateCommentReadSchema }
  );
  return response.data;
};

/** Deletes a reply and its reactions. */
export const deleteProjectUpdateComment = async (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string,
  commentId: string
): Promise<void> => {
  await apiClient.delete(
    projectUpdateCommentPath(workspaceId, parent, updateId, commentId)
  );
};

/** Adds the caller's reaction to an update or one of its replies. */
export const addProjectUpdateReaction = async (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string,
  body: ProjectUpdateReactionWrite
): Promise<ReactionGroup> => {
  const response = await apiClient.put<ReactionGroup>(
    projectUpdateReactionsPath(workspaceId, parent, updateId),
    body,
    { parse: ReactionGroupReadSchema }
  );
  return response.data;
};

/** Takes the caller's reaction off an update or one of its replies. */
export const removeProjectUpdateReaction = async (
  workspaceId: string,
  parent: UpdateParent,
  updateId: string,
  target: ProjectUpdateReactionWrite
): Promise<void> => {
  await apiClient.delete(
    projectUpdateReactionsPath(workspaceId, parent, updateId),
    { query: { emoji: target.emoji, comment_id: target.comment_id } }
  );
};
