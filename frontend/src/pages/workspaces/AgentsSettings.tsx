/**
 * The agents settings page. Only an owner or admin may manage agents, the same
 * as the server allows, so anyone else is told so and nothing is fetched.
 */

import type React from 'react';
import AgentsSection from '../../components/agents/AgentsSection';
import WorkspaceShell from '../../components/workspace/WorkspaceShell';
import { useWorkspace } from '../../hooks/useWorkspace';
import { canManageMembers } from '../../lib/capabilities';

/**
 * Renders the workspace's agents for an admin.
 *
 * @returns The page.
 */
const AgentsSettings: React.FC = () => {
  const { workspace } = useWorkspace();

  return (
    <WorkspaceShell title="Settings">
      {workspace !== null && (
        <div className="max-w-3xl space-y-8">
          {canManageMembers(workspace.role) ? (
            <AgentsSection workspace={workspace} />
          ) : (
            <p className="text-sm text-text-muted">
              Only workspace owners and admins can manage agents.
            </p>
          )}
        </div>
      )}
    </WorkspaceShell>
  );
};

export default AgentsSettings;
