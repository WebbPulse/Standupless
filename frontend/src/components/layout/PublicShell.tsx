/**
 * The frame every signed out page renders in: the home page, sign in, sign up
 * and the password and email pages. A slim top bar with the wordmark, the
 * section links and the two account actions, the page itself, and a short
 * footer, all on the near black public palette inside one centred container.
 *
 * The bar's "Log in" link is the signed out marker the browser suite waits for
 * after a sign out, so it only renders while nobody is signed in, and carries
 * the marker only once the session has settled, since the prerendered public
 * pages paint the link before any session is read. A signed in
 * visitor who lands on one of these pages sees a link back into the app in its
 * place, and their links to the home page hold it open with `?landing` rather
 * than sending them on into their workspace.
 *
 * Inside the desktop and mobile apps the public site is never shown, so the
 * sign in and other signed out pages there carry only the wordmark and, for
 * someone signed in, the way back into the app: no section links, no footer.
 */

import type React from 'react';
import { LuArrowRight } from 'react-icons/lu';
import { Link, NavLink } from 'react-router-dom';
import { Wordmark } from '../../brand';
import { useAuth } from '../../hooks/useAuth';
import { cn } from '@webbpulse/ui';
import { isAppShell } from '../../lib/shell';
import { PurchaseOnly } from '../billing/PurchaseOnly';
import {
  CONTACT_PATH,
  DOWNLOAD_PATH,
  LANDING_PARAM,
  PRICING_PATH,
  PRIVACY_PATH,
  REFUNDS_PATH,
  TERMS_PATH,
  WORKSPACES_PATH,
} from '../../lib/paths';
import {
  PILL_PRIMARY,
  PUBLIC_CONTAINER,
  PUBLIC_SECTIONS,
} from './publicStyles';

/**
 * The query the home page links carry: none for a visitor, and the parameter
 * that holds the page open for someone signed in, who would otherwise be sent
 * on into their workspace.
 */
const useHomeSearch = (): string => {
  const { isAuthenticated } = useAuth();
  return isAuthenticated ? `?${LANDING_PARAM}` : '';
};

const NAV_LINK =
  'rounded-xs text-[13px] whitespace-nowrap text-text-muted transition-colors hover:text-text';

/** The top bar: wordmark, section links, a hairline divider and the account actions. */
export const PublicNav: React.FC = () => {
  const { isAuthenticated, isLoading } = useAuth();
  const homeSearch = useHomeSearch();

  return (
    <header className="sticky top-0 z-30 border-b border-line bg-bg/85 backdrop-blur-md">
      <div className={cn(PUBLIC_CONTAINER, 'flex h-16 items-center gap-8')}>
        <Link
          to={{ pathname: '/', search: homeSearch }}
          className="shrink-0 rounded-xs transition-opacity duration-100 hover:opacity-80 active:opacity-70"
          aria-label="Standupless home"
        >
          <Wordmark size={20} />
        </Link>
        <nav aria-label="Product" className="hidden items-center gap-6 md:flex">
          {PUBLIC_SECTIONS.map((section) => (
            <Link
              key={section.id}
              to={{
                pathname: '/',
                search: homeSearch,
                hash: `#${section.id}`,
              }}
              className={NAV_LINK}
            >
              {section.label}
            </Link>
          ))}
          <PurchaseOnly>
            <Link to={PRICING_PATH} className={NAV_LINK}>
              Pricing
            </Link>
          </PurchaseOnly>
        </nav>
        <div className="ml-auto flex items-center gap-4">
          <span
            aria-hidden="true"
            className="hidden h-4 w-px bg-line-strong md:block"
          />
          {isAuthenticated ? (
            <Link
              to={WORKSPACES_PATH}
              className={cn(PILL_PRIMARY, 'h-8 px-3.5 text-[13px]')}
            >
              Open app
              <LuArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          ) : (
            <>
              <NavLink
                to="/login"
                className={NAV_LINK}
                data-testid={isLoading ? undefined : 'signed-out'}
              >
                Log in
              </NavLink>
              <NavLink
                to="/register"
                className={cn(PILL_PRIMARY, 'h-8 px-3.5 text-[13px]')}
              >
                Sign up
              </NavLink>
            </>
          )}
        </div>
      </div>
    </header>
  );
};

/** The installable apps' bar: the wordmark, and the way into the app once signed in. */
export const AppShellNav: React.FC = () => {
  const { isAuthenticated } = useAuth();

  return (
    <header className="sticky top-0 z-30 border-b border-line bg-bg/85 backdrop-blur-md">
      <div className={cn(PUBLIC_CONTAINER, 'flex h-16 items-center gap-8')}>
        <Wordmark size={20} className="shrink-0" />
        {isAuthenticated && (
          <div className="ml-auto flex items-center">
            <Link
              to={WORKSPACES_PATH}
              className={cn(PILL_PRIMARY, 'h-8 px-3.5 text-[13px]')}
            >
              Open app
              <LuArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
            </Link>
          </div>
        )}
      </div>
    </header>
  );
};

/** The year the footer's notice carries, read once when the bundle loads. */
const YEAR = new Date().getFullYear();

const FOOTER_LINK =
  'rounded-xs text-text-muted transition-colors hover:text-text';

/** The footer: the wordmark, the product, account and legal links, and the notice. */
export const PublicFooter: React.FC = () => {
  const homeSearch = useHomeSearch();

  return (
    <footer className="border-t border-line">
      <div
        className={cn(
          PUBLIC_CONTAINER,
          'grid gap-10 py-14 text-[13px] sm:grid-cols-[1fr_auto_auto_auto] sm:gap-16'
        )}
      >
        <div className="space-y-4">
          <Wordmark size={18} />
          <p className="text-text-faint">© {String(YEAR)} Standupless</p>
        </div>
        <nav aria-label="Product links" className="space-y-3">
          <p className="font-medium text-text">Product</p>
          <ul className="space-y-2.5">
            {PUBLIC_SECTIONS.map((section) => (
              <li key={section.id}>
                <Link
                  to={{
                    pathname: '/',
                    search: homeSearch,
                    hash: `#${section.id}`,
                  }}
                  className={FOOTER_LINK}
                >
                  {section.label}
                </Link>
              </li>
            ))}
            <PurchaseOnly>
              <li>
                <Link to={PRICING_PATH} className={FOOTER_LINK}>
                  Pricing
                </Link>
              </li>
            </PurchaseOnly>
            <li>
              <Link to={DOWNLOAD_PATH} className={FOOTER_LINK}>
                Download
              </Link>
            </li>
          </ul>
        </nav>
        <nav aria-label="Account links" className="space-y-3">
          <p className="font-medium text-text">Account</p>
          <ul className="space-y-2.5">
            <li>
              <Link to="/login" className={FOOTER_LINK}>
                Log in
              </Link>
            </li>
            <li>
              <Link to="/register" className={FOOTER_LINK}>
                Sign up
              </Link>
            </li>
            <li>
              <Link to="/forgot-password" className={FOOTER_LINK}>
                Reset password
              </Link>
            </li>
          </ul>
        </nav>
        <nav aria-label="Legal links" className="space-y-3">
          <p className="font-medium text-text">Legal</p>
          <ul className="space-y-2.5">
            <li>
              <Link to={PRIVACY_PATH} className={FOOTER_LINK}>
                Privacy
              </Link>
            </li>
            <li>
              <Link to={TERMS_PATH} className={FOOTER_LINK}>
                Terms
              </Link>
            </li>
            <li>
              <Link to={REFUNDS_PATH} className={FOOTER_LINK}>
                Refunds
              </Link>
            </li>
            <li>
              <Link to={CONTACT_PATH} className={FOOTER_LINK}>
                Contact
              </Link>
            </li>
          </ul>
        </nav>
      </div>
    </footer>
  );
};

/** Props for PublicShell: the page and an optional class for its main area. */
export interface PublicShellProps {
  children: React.ReactNode;
  className?: string;
}

/**
 * The bar, the page and the footer on the public palette, or the app bar and
 * no footer inside an installable app. The page is the `main` landmark, so a
 * page passes its sections rather than its own `main`.
 */
export const PublicShell: React.FC<PublicShellProps> = ({
  children,
  className = '',
}) => {
  const inApp = isAppShell();
  return (
    <div className="public-site flex min-h-screen flex-col bg-bg text-text">
      {inApp ? <AppShellNav /> : <PublicNav />}
      <main className={cn('flex-1', className)}>{children}</main>
      {!inApp && <PublicFooter />}
    </div>
  );
};

export default PublicShell;
