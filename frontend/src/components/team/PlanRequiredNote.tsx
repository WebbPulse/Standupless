/**
 * The line a team settings section shows when the workspace's plan does not
 * include its feature, with a link to the billing page, which lists the plans
 * on sale.
 */

import type React from 'react';
import { billingSettingsPath } from '../../lib/billing';
import TextLink from '../ui/link';

/** Props for PlanRequiredNote. */
export interface PlanRequiredNoteProps {
  /** The workspace slug the billing link points into. */
  slug: string;
}

/** Says the feature needs a paid plan and links to where to upgrade. */
export const PlanRequiredNote: React.FC<PlanRequiredNoteProps> = ({ slug }) => (
  <p className="rounded-md border border-line bg-surface px-3 py-2 text-sm text-text-muted">
    Not included in this workspace&apos;s plan.{' '}
    <TextLink to={billingSettingsPath(slug)}>View plans</TextLink>
  </p>
);

export default PlanRequiredNote;
