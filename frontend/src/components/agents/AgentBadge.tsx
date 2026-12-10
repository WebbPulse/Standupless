/**
 * The marker beside an agent's name, so an agent never reads as a person.
 */

import type React from 'react';
import { Badge } from '../ui/badge';

/** Props for AgentBadge. */
export interface AgentBadgeProps {
  className?: string;
}

/**
 * A small "Agent" pill.
 *
 * @param props - The badge's classes.
 * @returns The badge.
 */
export const AgentBadge: React.FC<AgentBadgeProps> = ({ className = '' }) => (
  <Badge tone="accent" className={className}>
    Agent
  </Badge>
);

export default AgentBadge;
