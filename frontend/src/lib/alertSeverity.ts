/** The names alert severities read as in the interface. */

import type { AlertSeverity } from '../types/Api';

/** How each severity reads in the interface. */
export const SEVERITY_LABELS: Readonly<Record<AlertSeverity, string>> = {
  critical: 'Critical',
  error: 'Error',
  warning: 'Warning',
  info: 'Info',
};
