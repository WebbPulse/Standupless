/**
 * The "Continue with X" buttons, one per provider the deployment reports.
 * Rendered as anchors because the start route redirects to a host that sends no
 * CORS headers, so it must be a real navigation.
 */

import type React from 'react';
import {
  APPLE_PROVIDER,
  GITHUB_PROVIDER,
  GOOGLE_PROVIDER,
} from '@webbpulse/auth';
import { useOAuthProviderLinks } from '@webbpulse/auth/react';
import { useOAuthProviders } from '@webbpulse/discovery/react';
import { FaApple, FaGithub, FaGoogle } from 'react-icons/fa';
import { LuLogIn } from 'react-icons/lu';
import { getIdentityClient, identityOrigin } from '../../api/identityClient';
import { cn } from '@webbpulse/ui';

/** Props for OAuthProviderButtons: where to land after the callback. */
export interface OAuthProviderButtonsProps {
  /** Where to land after the callback, as a path on this frontend. */
  returnTo?: string;
  disabled?: boolean;
}

/**
 * The provider's mark, where this build has one.
 *
 * @param props - The provider id.
 * @returns The provider's icon, or a generic sign-in icon.
 */
const ProviderIcon: React.FC<{ provider: string }> = ({ provider }) => {
  const className = 'h-3.5 w-3.5';
  if (provider === GOOGLE_PROVIDER)
    return <FaGoogle className={className} aria-hidden="true" />;
  if (provider === GITHUB_PROVIDER)
    return <FaGithub className={className} aria-hidden="true" />;
  if (provider === APPLE_PROVIDER)
    return <FaApple className={className} aria-hidden="true" />;
  return <LuLogIn className={className} aria-hidden="true" />;
};

/**
 * One anchor per provider, or nothing when the deployment offers none.
 *
 * @param props - Where to land after the callback, and the disabled state.
 * @returns The provider anchors, or null when there are none to show.
 */
const OAuthProviderButtons: React.FC<OAuthProviderButtonsProps> = ({
  returnTo,
  disabled = false,
}) => {
  const providers = useOAuthProviders({ identityOrigin: identityOrigin() });
  const links = useOAuthProviderLinks({
    client: getIdentityClient(),
    providers,
    ...(returnTo === undefined ? {} : { returnTo }),
  });

  if (links.length === 0) return null;

  return (
    <div className="space-y-2">
      {links.map((link) => (
        <a
          key={link.id}
          href={disabled ? undefined : link.href}
          aria-disabled={disabled ? 'true' : undefined}
          className={cn(
            'inline-flex h-8 w-full items-center justify-center gap-2 rounded-sm border px-3 text-sm font-medium transition-colors duration-100',
            link.id === APPLE_PROVIDER
              ? 'border-black bg-black text-white hover:bg-black/85 dark:border-white dark:bg-white dark:text-black dark:hover:bg-white/85'
              : 'border-line-strong bg-bg text-text hover:bg-raised',
            disabled ? 'pointer-events-none opacity-50' : ''
          )}
        >
          <ProviderIcon provider={link.id} />
          <span>Continue with {link.displayName}</span>
        </a>
      ))}
    </div>
  );
};

export default OAuthProviderButtons;
