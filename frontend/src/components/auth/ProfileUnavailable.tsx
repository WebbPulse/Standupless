/**
 * The screen a signed in session sees when its profile could not be read. The
 * session is valid, but without the profile nothing says whether the address is
 * confirmed, so no workspace page is mounted and no workspace call is made. It
 * offers to read the profile again and to sign out.
 */

import type React from 'react';
import { useState } from 'react';
import AuthLayout from '../../pages/authentication/AuthLayout';
import AuthSubmitButton from '../../pages/authentication/AuthSubmitButton';
import { useAuth } from '../../hooks/useAuth';
import Button from '../ui/button';

/**
 * Says the account could not be loaded and offers a retry and sign out.
 *
 * @returns The profile unavailable screen.
 */
const ProfileUnavailable: React.FC = () => {
  const { checkAuthStatus, logout } = useAuth();
  const [retrying, setRetrying] = useState(false);

  const retry = async (): Promise<void> => {
    setRetrying(true);
    try {
      await checkAuthStatus();
    } finally {
      setRetrying(false);
    }
  };

  return (
    <AuthLayout
      title="We could not load your account"
      subtitle="Your session is fine, but your profile did not load."
    >
      <div data-testid="profile-unavailable" className="space-y-5">
        <p className="text-sm text-text">
          Try again in a moment. If you just created your account, check your
          email for the verification link first.
        </p>
        <AuthSubmitButton onClick={() => void retry()} disabled={retrying}>
          {retrying ? 'Loading' : 'Try again'}
        </AuthSubmitButton>
        <div className="flex justify-end">
          <Button variant="ghost" size="sm" onClick={() => void logout()}>
            Sign out
          </Button>
        </div>
      </div>
    </AuthLayout>
  );
};

export default ProfileUnavailable;
