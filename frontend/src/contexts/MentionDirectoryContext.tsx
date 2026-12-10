/**
 * Provides the workspace's mention directory, so a rendered `@handle` shows the
 * handle the person uses today even when the text was written before a rename.
 * Read from the workspace member list the pickers already share. Outside a
 * workspace the directory is empty and a mention renders as written. The
 * members behind the handles are provided too, so a mention opens a card with
 * the person's status, and keyed by user id so an avatar or a name opens
 * the same card. The workspace's agents are provided apart, because they hold
 * no team membership and a team's mention picker would otherwise never offer them.
 */

import type React from 'react';
import { useMemo } from 'react';
import { useWorkspaceMembers } from '../hooks/useWorkspaceMembers';
import { agentsOf } from '../lib/issuePeople';
import { mentionDirectory, mentionMembers } from '../lib/mentions';
import { MentionDirectoryContext } from './MentionDirectoryContextDefinition';
import {
  MembersByIdContext,
  MentionAgentsContext,
  MentionMembersContext,
} from './MentionMembersContextDefinition';

/** Props for MentionDirectoryProvider: the workspace whose members name the handles. */
export interface MentionDirectoryProviderProps {
  workspaceId: string;
  children: React.ReactNode;
}

/** Builds the directory from the workspace's members and provides it. */
const MentionDirectoryProvider: React.FC<MentionDirectoryProviderProps> = ({
  workspaceId,
  children,
}) => {
  const members = useWorkspaceMembers(workspaceId);
  const directory = useMemo(() => mentionDirectory(members), [members]);
  const named = useMemo(() => mentionMembers(members), [members]);
  const byId = useMemo(
    () => new Map(members.map((member) => [member.user_id, member])),
    [members]
  );
  const agents = useMemo(() => agentsOf(members), [members]);
  return (
    <MentionDirectoryContext.Provider value={directory}>
      <MentionMembersContext.Provider value={named}>
        <MembersByIdContext.Provider value={byId}>
          <MentionAgentsContext.Provider value={agents}>
            {children}
          </MentionAgentsContext.Provider>
        </MembersByIdContext.Provider>
      </MentionMembersContext.Provider>
    </MentionDirectoryContext.Provider>
  );
};

export default MentionDirectoryProvider;
