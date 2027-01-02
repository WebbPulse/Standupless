/**
 * The privacy policy, in plain language: what Standupless stores, where it
 * runs, who else touches the data, how long it is kept, how to delete it, and
 * why the site shows no cookie banner.
 */

import {
  ContactLink,
  LegalList,
  LegalPage,
  LegalSection,
} from '@webbpulse/app-shell/legal';
import type React from 'react';
import TextLink from '../../components/ui/link';
import {
  CONTACT_LINK_CLASS,
  LEGAL_LIST_CLASS,
  legalPageFrame,
  legalSectionStyle,
  useLegalDocumentTitle,
} from './frame';
import { LEGAL_OPERATOR } from '../../lib/legal';
import { TERMS_PATH } from '../../lib/paths';

/** The privacy policy page. */
const Privacy: React.FC = () => {
  useLegalDocumentTitle('Privacy Policy');

  return (
    <LegalPage
      {...legalPageFrame}
      title="Privacy Policy"
      summary="What Standupless collects, why, where it is kept, and how to get it deleted."
    >
      <LegalSection {...legalSectionStyle} heading="1. Who runs Standupless">
        <p>
          Standupless is run by {LEGAL_OPERATOR}. It is in active development.
          This policy has not been reviewed by a lawyer; it is an honest
          description of how the service handles data. Questions go to{' '}
          <ContactLink className={CONTACT_LINK_CLASS} />.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="2. What we collect">
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>
            <strong className="text-text">Account details:</strong> your email
            address, an optional display name, whether your email is verified,
            and a hash of your password. If you add a passkey, a second factor
            or an API key, the public key, the encrypted second factor secret or
            a hash of the key is stored with your account.
          </li>
          <li>
            <strong className="text-text">Sign in with a provider:</strong> if
            you sign in with Google, GitHub or Apple, we receive your email
            address and name from that provider and store a link between the two
            accounts.
          </li>
          <li>
            <strong className="text-text">Workspace content:</strong> the
            workspaces, teams, issues, comments, projects, cycles, views, labels
            and share links you and your teammates create, and who created or
            changed them.
          </li>
          <li>
            <strong className="text-text">Attachments:</strong> files you upload
            to an issue or comment.
          </li>
          <li>
            <strong className="text-text">Reports:</strong> when you report an
            issue or a comment, WebbPulse receives a copy of its text as it was
            then, a link to it, the workspace name, your name and email address,
            and what you write. We use it to act on the report, and we do not
            tell the workspace who reported it. The copy is an email, so it
            stays after the issue or comment is deleted.
          </li>
          <li>
            <strong className="text-text">Operational logs:</strong> request
            logs, error reports and traces, which include IP addresses and
            account identifiers, used to keep the service running and secure.
          </li>
        </LegalList>
        <p>
          We do not use analytics, advertising or tracking tools, and we do not
          sell or share your data for marketing.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="3. The GitHub App">
        <p>
          A workspace admin can install the Standupless GitHub App on a GitHub
          account or organization. It links pull requests and commits to issues.
          With it installed, Standupless receives events for pull requests,
          pushes and the installation itself, and can read issues, pull
          requests, repository metadata, branch names and commit messages in the
          repositories you choose. It stores the pull request number, title,
          state and author login for linked issues. It writes only its own pull
          request comment and its own check run, and asks for no organization or
          account permissions. The GitHub sign in used during installation only
          proves who you are; that token is revoked straight away. You can
          remove the app from GitHub at any time.
        </p>
      </LegalSection>

      <LegalSection
        {...legalSectionStyle}
        heading="4. Where it lives and who else touches it"
      >
        <p>
          Standupless runs on Amazon Web Services in the US West (Oregon)
          region, us-west-2. Data is encrypted in transit and at rest. The
          services involved are:
        </p>
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>
            <strong className="text-text">Amazon Web Services:</strong> hosting,
            the database, attachment storage in Amazon S3, and email through
            Amazon SES for verification, password reset, invitation and
            notification messages.
          </li>
          <li>
            <strong className="text-text">GitHub:</strong> only when you connect
            the GitHub App or sign in with GitHub. Connected installations show
            their GitHub avatar, which your browser loads from GitHub.
          </li>
          <li>
            <strong className="text-text">Google:</strong> only when you sign in
            with Google.
          </li>
          <li>
            <strong className="text-text">Stripe:</strong> only when a workspace
            buys a paid plan. Standupless sends Stripe the workspace name and
            the buyer&apos;s email address, and Stripe takes the card details
            directly. Standupless never sees or stores card numbers; it keeps
            only the plan, the seat count and the Stripe customer and
            subscription ids.
          </li>
        </LegalList>
        <p>No other third party receives your data.</p>
      </LegalSection>

      <LegalSection
        {...legalSectionStyle}
        heading="5. Cookies and browser storage"
      >
        <p>
          Standupless shows no cookie banner because everything it stores in
          your browser is strictly necessary for the service or remembers a
          choice you made:
        </p>
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>
            One cookie, <code className="text-text">wp_refresh</code>, keeps you
            signed in. It is HttpOnly, Secure, limited to the sign in endpoints,
            and removed when you sign out.
          </li>
          <li>
            Local storage remembers your light or dark theme and which teams you
            expanded in the sidebar.
          </li>
        </LegalList>
        <p>
          There are no analytics, advertising or third party cookies, and fonts
          are served from Standupless itself.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="6. How long we keep it">
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>Account and workspace data: until you or an admin delete it.</li>
          <li>Operational logs and traces: 7 days.</li>
          <li>Replaced or deleted versions of attachments: 7 days.</li>
          <li>Database backups: up to 35 days.</li>
        </LegalList>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="7. Deleting your data">
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>
            A workspace owner or admin can delete a team from its settings,
            which permanently removes its issues, comments, attachments, cycles,
            views and GitHub links.
          </li>
          <li>
            A workspace owner or admin can delete the whole workspace from its
            settings. It is permanently deleted 14 days later, with its teams,
            issues, comments, attachments, views, share links, API keys and
            GitHub connection, and any owner or admin can cancel until then.
          </li>
          <li>
            You can delete your account from your security settings. It is
            deleted as soon as you confirm: you are signed out everywhere, and
            your sign in methods, API keys, connected apps, profile, memberships
            and any workspace nobody else is in are removed straight away.
            Issues and comments you wrote stay in their workspaces and show as
            written by a deleted user.
          </li>
        </LegalList>
        <p>
          You can also email <ContactLink className={CONTACT_LINK_CLASS} /> from
          the address on the account and we will do it for you. Deleted data
          leaves the backups as they age out.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="8. Your rights">
        <p>
          You can ask for a copy of your data, a correction, or deletion at any
          time, wherever you live. Email{' '}
          <ContactLink className={CONTACT_LINK_CLASS} /> and expect a reply
          within 30 days.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="9. Children">
        <p>
          Standupless is not meant for anyone under 16, and we do not knowingly
          collect data from them.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="10. Security">
        <p>
          If you find a security issue, please report it privately to{' '}
          <ContactLink className={CONTACT_LINK_CLASS} /> with enough detail to
          reproduce it, and give us a reasonable chance to fix it before sharing
          it. Please do not access other people&apos;s data or disrupt the
          service while testing.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="11. Changes">
        <p>
          When this policy changes, the effective date above changes with it.
          See also the <TextLink to={TERMS_PATH}>Terms of Service</TextLink>.
        </p>
      </LegalSection>
    </LegalPage>
  );
};

export default Privacy;
