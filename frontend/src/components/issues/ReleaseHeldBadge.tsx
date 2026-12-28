/**
 * The marker an issue carries once a release has shipped every pull request
 * linked to it while `Refs` kept it open, so it does not read as still waiting
 * for a release. The tooltip names the release and when it merged. An issue
 * with no hold draws nothing.
 */

import type React from 'react';
import { LuPackageCheck } from 'react-icons/lu';
import { cn } from '@webbpulse/ui';
import {
  releaseHoldTitle,
  type ReleaseHoldFields,
} from '../../lib/releaseHold';

/** Props for ReleaseHeldBadge: the issue's release hold fields and optional classes. */
export interface ReleaseHeldBadgeProps {
  issue: ReleaseHoldFields;
  className?: string;
}

/** Shows that an open issue's linked work is already released. */
export const ReleaseHeldBadge: React.FC<ReleaseHeldBadgeProps> = ({
  issue,
  className,
}) => {
  const title = releaseHoldTitle(issue);
  if (title === null) return null;
  return (
    <span
      title={title}
      className={cn(
        'inline-flex h-5 shrink-0 items-center gap-1 rounded-full border border-warning/40 px-1.5 text-2xs whitespace-nowrap text-warning',
        className
      )}
    >
      <LuPackageCheck aria-hidden="true" className="h-3 w-3" />
      <span>Released, held open</span>
    </span>
  );
};

export default ReleaseHeldBadge;
