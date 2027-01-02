/**
 * The line a team settings section shows when the workspace's plan does not
 * include its feature: which plan does, and a link to the billing page.
 */

import type React from 'react';
import { FEATURE_PLAN_NAMES, type GatedFeature } from '../../lib/billing';
import { PlanAvailabilityNote } from '../billing/PurchaseOnly';

/** Props for PlanRequiredNote. */
export interface PlanRequiredNoteProps {
  feature: GatedFeature;
  /** What the feature is called in the sentence, such as "Triage". */
  name: string;
  /** The workspace slug the billing link points into. */
  slug: string;
}

/** Says a feature needs a higher plan and links to where to upgrade. */
export const PlanRequiredNote: React.FC<PlanRequiredNoteProps> = ({
  feature,
  name,
  slug,
}) => (
  <p className="rounded-md border border-line bg-surface px-3 py-2 text-sm text-text-muted">
    <PlanAvailabilityNote slug={slug}>
      {name} needs the {FEATURE_PLAN_NAMES[feature]} plan.
    </PlanAvailabilityNote>
  </p>
);

export default PlanRequiredNote;
