/** Takes a join or invite token out of the address and holds it for the page. */

import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  addressInviteToken,
  keepInviteToken,
  keptInviteToken,
  withoutInviteToken,
  type InviteTokenKind,
} from '../lib/inviteToken';

/** What the page knows about its token. */
export interface InviteTokenRead {
  /** The token, or null when neither the address nor this tab holds one. */
  token: string | null;
  /** Whether the token is still in the address, about to be taken out. */
  moving: boolean;
}

/**
 * Moves the token from the address into this tab's session storage, so neither
 * the address nor a sign in's return address carries it, and reads it back when
 * the visitor returns. The page waits while `moving` is set, because leaving
 * before then would leave the token in the browser's history.
 *
 * @param kind - The page asking.
 * @returns The token and whether it is still being moved.
 */
export const useInviteToken = (kind: InviteTokenKind): InviteTokenRead => {
  const { pathname, search, hash } = useLocation();
  const navigate = useNavigate();
  const arriving = addressInviteToken(hash, search);
  const [token, setToken] = useState(() => arriving ?? keptInviteToken(kind));
  if (arriving !== null && arriving !== token) setToken(arriving);

  useEffect(() => {
    if (arriving === null) return;
    keepInviteToken(kind, arriving);
    void navigate(
      { pathname, search: withoutInviteToken(search) },
      { replace: true }
    );
  }, [arriving, kind, navigate, pathname, search]);

  return { token, moving: arriving !== null };
};
