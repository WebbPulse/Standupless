/**
 * The wrappers every price, upgrade, Checkout, billing portal and plans link
 * renders in. They show their children on the web and the desktop app, and
 * nothing that sells in the mobile apps.
 */

import type React from 'react';
import { Navigate, Outlet } from 'react-router-dom';
import { billingSettingsPath } from '../../lib/billing';
import { usePurchasesOffered } from '../../lib/purchases';
import TextLink from '../ui/link';

/** Props for PurchaseOnly. */
export interface PurchaseOnlyProps {
  children: React.ReactNode;
  /** What the mobile apps show in its place, nothing by default. */
  fallback?: React.ReactNode;
}

/** Renders its children only where a plan may be sold. */
export const PurchaseOnly: React.FC<PurchaseOnlyProps> = ({
  children,
  fallback = null,
}) => <>{usePurchasesOffered() ? children : fallback}</>;

/** The layout route for pages that sell, which the mobile apps never open. */
export const PurchaseRoute: React.FC = () =>
  usePurchasesOffered() ? <Outlet /> : <Navigate to="/" replace />;

/** Props for PlanAvailabilityNote. */
export interface PlanAvailabilityNoteProps {
  /** The sentence that names the plan, shown where a plan may be sold. */
  children: React.ReactNode;
  /** The workspace slug the plans link points into. */
  slug: string;
}

/** Says a feature needs another plan, with a link to the plans where sold. */
export const PlanAvailabilityNote: React.FC<PlanAvailabilityNoteProps> = ({
  children,
  slug,
}) => (
  <PurchaseOnly fallback="Not included in this workspace's plan.">
    {children} <TextLink to={billingSettingsPath(slug)}>View plans</TextLink>
  </PurchaseOnly>
);
