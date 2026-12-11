/**
 * The second-factor lockout as the forms word it: after too many wrong codes
 * the identity service refuses with a `rate-limited` outcome carrying how long
 * to wait, and the form says how long is left.
 */

/** The inline error for a lockout with `remainingMs` left, in whole minutes. */
export const lockoutMessage = (remainingMs: number): string => {
  const minutes = Math.max(1, Math.ceil(remainingMs / 60000));
  return `Too many attempts, try again in ${minutes} ${minutes === 1 ? 'minute' : 'minutes'}.`;
};
