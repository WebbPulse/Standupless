/**
 * The terms of service, in plain language: who runs Standupless, what an
 * account holder agrees to, who owns the content, how paid plans are billed,
 * and the limits on what the service promises while it is in development.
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
import { PurchaseOnly } from '../../components/billing/PurchaseOnly';
import { PRICING_PATH, PRIVACY_PATH, REFUNDS_PATH } from '../../lib/paths';
import { LEGAL_GOVERNING_STATE, LEGAL_OPERATOR } from '../../lib/legal';

/** The terms of service page. */
const Terms: React.FC = () => {
  useLegalDocumentTitle('Terms of Service');

  return (
    <LegalPage
      {...legalPageFrame}
      title="Terms of Service"
      summary="The rules for using Standupless, written to be read."
    >
      <LegalSection {...legalSectionStyle} heading="1. Who we are">
        <p>
          Standupless is run by {LEGAL_OPERATOR}. These terms have not been
          reviewed by a lawyer. By creating an account or using Standupless you
          agree to them. Questions go to{' '}
          <ContactLink className={CONTACT_LINK_CLASS} />.
        </p>
      </LegalSection>

      <LegalSection
        {...legalSectionStyle}
        heading="2. The service is in development"
      >
        <p>
          Standupless is under active development. Features change, things
          break, and the service may be unavailable at times. It is offered as
          is, without any warranty, and there is no service level commitment.
          Keep your own copy of anything you cannot afford to lose.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="3. Your account">
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>You must be at least 16 to use Standupless.</li>
          <li>
            Give a real email address and keep your password, passkeys and API
            keys to yourself. You are responsible for what happens under your
            account.
          </li>
          <li>
            Tell us at <ContactLink className={CONTACT_LINK_CLASS} /> if you
            think someone else has access to it.
          </li>
        </LegalList>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="4. Your content">
        <p>
          You and your workspace own what you put into Standupless: issues,
          comments, attachments and everything else. You give us permission only
          to store, process and show it to the people you share it with, which
          is what running the service takes. Workspace owners and admins decide
          who can see a workspace and can remove its content.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="5. Acceptable use">
        <p>Do not use Standupless to:</p>
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>break the law or infringe someone else&apos;s rights;</li>
          <li>
            harass, threaten or abuse anyone, or post content that is hateful or
            sexually explicit;
          </li>
          <li>upload malware or content you have no right to share;</li>
          <li>
            probe, overload or get around the limits and security of the
            service, other than reporting a vulnerability as the privacy policy
            describes;
          </li>
          <li>access workspaces or data that are not yours.</li>
        </LegalList>
        <p>
          We may suspend or close an account that does, and we will tell you why
          when we can.
        </p>
        <p>
          To report an issue or a comment, choose Report from its menu, or email{' '}
          <ContactLink className={CONTACT_LINK_CLASS} />. A report from the menu
          sends WebbPulse a copy of the reported text. We review reports, and a
          workspace admin can suspend or remove a member at any time.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="6. GitHub">
        <p>
          Connecting the GitHub App is optional. When you connect it, your use
          of GitHub stays under GitHub&apos;s own terms, and you can disconnect
          it from GitHub at any time.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="7. Plans and payment">
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>
            The Free plan costs nothing. Paid plans are billed per seat, monthly
            or annually, at the prices on the{' '}
            <PurchaseOnly fallback="pricing">
              <TextLink to={PRICING_PATH}>pricing</TextLink>
            </PurchaseOnly>{' '}
            page, and are paid in advance by card through Stripe.
          </li>
          <li>
            A paid plan renews at the end of each period until it is cancelled.
            Seat changes partway through a period are prorated on the next
            invoice.
          </li>
          <li>
            You can cancel at any time and keep the paid plan until the end of
            the period you paid for. Past charges are not refunded, as the{' '}
            <TextLink to={REFUNDS_PATH}>
              Cancellation and Refund Policy
            </TextLink>{' '}
            explains.
          </li>
          <li>
            A price change applies from your next billing period, and you will
            be told before it does.
          </li>
        </LegalList>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="8. Ending your use">
        <p>
          You can stop using Standupless at any time and ask for your account to
          be deleted, as the{' '}
          <TextLink to={PRIVACY_PATH}>Privacy Policy</TextLink> explains. We may
          wind the service down; if we do, we will give reasonable notice before
          it closes.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="9. Limits on liability">
        <p>
          To the extent the law allows, {LEGAL_OPERATOR} is not liable for
          indirect or consequential losses, or for lost data, profits or
          business, arising from your use of the service.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="10. Governing law">
        <p>
          These terms are governed by the laws of the State of{' '}
          {LEGAL_GOVERNING_STATE}, United States.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="11. Changes">
        <p>
          When these terms change, the effective date above changes with it.
          Using Standupless after a change means you accept the new terms.
        </p>
      </LegalSection>
    </LegalPage>
  );
};

export default Terms;
