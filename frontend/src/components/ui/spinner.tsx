/**
 * The page-level loading state: the shared `@webbpulse/ui` Spinner, centred
 * with room around it, used by the route guards and by any page waiting on a
 * first read. The ring and its status semantics come from the package; this
 * file owns only where it sits.
 */

import type React from 'react';
import { Spinner as SharedSpinner } from '@webbpulse/ui';

/** Props for Spinner: an accessible label for screen readers. */
export interface SpinnerProps {
  label?: string;
}

/** A centred spinner with a screen reader label. */
const Spinner: React.FC<SpinnerProps> = ({ label = 'Loading' }) => (
  <div className="flex items-center justify-center p-8">
    <SharedSpinner size="sm" label={label} />
  </div>
);

export default Spinner;
