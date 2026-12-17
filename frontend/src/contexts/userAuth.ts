/**
 * The `@webbpulse/auth` provider and hooks bound to the Standupless user, so
 * the signed in profile reads as `UserRead` wherever it is taken from context.
 */

import { createAuthContext } from '@webbpulse/auth/react';
import type { UserRead } from '../types/Api';

/** The auth provider and hooks typed to {@link UserRead}. */
export const userAuth = createAuthContext<UserRead>();
