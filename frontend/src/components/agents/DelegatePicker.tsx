/**
 * Picks the agent an issue is delegated to, beside its assignee. Only agents
 * are offered, and only active ones, with "No delegate" first to take the
 * delegation back. The assignee stays accountable; the delegate does the work.
 */

import type React from 'react';
import { LuBot } from 'react-icons/lu';
import type { WorkspaceAgent } from '../../api/agentSessions';
import { useWorkspaceAgents } from '../../hooks/useAgentSessions';
import { PickerButton, type PickerVariant } from '../issues/PropertyPickers';
import Avatar from '../ui/avatar';
import { Combobox, type ComboboxOption } from '../ui/combobox';
import { Popover } from '../ui/popover';
import AgentBadge from './AgentBadge';

/** The value the "No delegate" row carries. */
const NONE = '';

/** Props for DelegatePicker. */
export interface DelegatePickerProps {
  workspaceId: string;
  /** The delegated agent's id, or null for none. */
  value: string | null;
  onChange: (agentId: string | null) => void;
  /** Shows the delegate without letting it change, for a read only caller. */
  disabled?: boolean;
  variant?: PickerVariant;
}

/**
 * How an agent reads: its full name when it has one, otherwise its handle.
 *
 * @param agent - The agent, if it is known.
 * @returns The name.
 */
const agentName = (agent: WorkspaceAgent | undefined): string => {
  if (agent === undefined) return 'Unknown agent';
  return agent.full_name.trim() === '' ? agent.name : agent.full_name;
};

/**
 * The delegate picker.
 *
 * @param props - The workspace, the current delegate and the change handler.
 * @returns The picker.
 */
export const DelegatePicker: React.FC<DelegatePickerProps> = ({
  workspaceId,
  value,
  onChange,
  disabled = false,
  variant = 'rail',
}) => {
  const agents = useWorkspaceAgents(workspaceId).data;
  const current =
    value === null ? undefined : agents.find((agent) => agent.id === value);
  const pickable = agents.filter(
    (agent) => agent.status === 'active' || agent.id === value
  );
  const options: ComboboxOption[] = [
    {
      value: NONE,
      label: 'No delegate',
      icon: <LuBot className="h-3.5 w-3.5" />,
    },
    ...pickable.map((agent) => ({
      value: agent.id,
      label: agentName(agent),
      icon: <Avatar name={agentName(agent)} src={agent.avatar_url} size="xs" />,
      keywords: [agent.name],
      detail: agent.status === 'suspended' ? 'Agent · Suspended' : 'Agent',
    })),
  ];
  const label = value === null ? 'No delegate' : agentName(current);

  return (
    <Popover
      label="Delegate"
      align="start"
      block={variant === 'rail'}
      contentClassName="w-64"
      trigger={(trigger) => (
        <PickerButton
          trigger={trigger}
          field="Delegate"
          icon={
            value === null ? (
              <LuBot className="h-3.5 w-3.5" />
            ) : (
              <Avatar
                name={label}
                src={current?.avatar_url ?? null}
                size="xs"
              />
            )
          }
          text={
            value === null ? (
              label
            ) : (
              <span className="inline-flex items-center gap-1.5">
                {label}
                <AgentBadge />
              </span>
            )
          }
          spoken={value === null ? label : `${label}, agent`}
          empty={value === null}
          variant={variant}
          disabled={disabled}
          className=""
        />
      )}
    >
      {(close) => (
        <Combobox
          label="Delegate"
          placeholder="Delegate to an agent"
          options={options}
          selected={[value ?? NONE]}
          onSelect={(picked) => {
            close();
            const next = picked === NONE ? null : picked;
            if (next !== value) onChange(next);
          }}
        />
      )}
    </Popover>
  );
};

export default DelegatePicker;
