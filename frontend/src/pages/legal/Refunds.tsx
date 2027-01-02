/**
 * The cancellation and refund policy, in plain language: a paid plan can be
 * cancelled at any time, keeps working until the end of the period already
 * paid for, and past charges are not refunded.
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
import { PRICING_PATH, TERMS_PATH } from '../../lib/paths';

/** The cancellation and refund policy page. */
const Refunds: React.FC = () => {
  useLegalDocumentTitle('Cancellation and Refund Policy');

  return (
    <LegalPage
      {...legalPageFrame}
      title="Cancellation and Refund Policy"
      summary="How to cancel a paid plan, what happens after, and when money is returned."
    >
      <LegalSection {...legalSectionStyle} heading="1. Cancel anytime">
        <p>
          A workspace owner or admin can cancel a paid plan at any time from the
          billing portal in the workspace settings. There is no notice period
          and no cancellation fee.
        </p>
      </LegalSection>

      <LegalSection
        {...legalSectionStyle}
        heading="2. Access until the end of the paid period"
      >
        <p>
          After you cancel, the workspace keeps its paid plan until the end of
          the monthly or annual period you already paid for. It then moves to
          the Free plan. Nothing is deleted when that happens; the Free limits
          apply from then on.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="3. No refunds">
        <p>
          Payments are not refunded, in full or in part, including for the
          unused part of a monthly or annual period, for seats removed partway
          through a period, or for a plan cancelled early.
        </p>
        <LegalList className={LEGAL_LIST_CLASS}>
          <li>
            Removing seats partway through a period lowers the next invoice
            rather than returning money for the current one.
          </li>
          <li>
            If you were charged by mistake, such as a duplicate charge, write to{' '}
            <ContactLink className={CONTACT_LINK_CLASS} /> and it will be
            corrected.
          </li>
        </LegalList>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="4. Failed payments">
        <p>
          If a renewal payment fails, the workspace moves to the Free plan until
          the payment goes through, then returns to its paid plan.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="5. Prices and changes">
        <p>
          Current prices are on the{' '}
          <PurchaseOnly fallback="pricing">
            <TextLink to={PRICING_PATH}>pricing</TextLink>
          </PurchaseOnly>{' '}
          page. A price change applies from your next billing period, and you
          will be told before it does. This policy is part of the{' '}
          <TextLink to={TERMS_PATH}>Terms of Service</TextLink>.
        </p>
      </LegalSection>

      <LegalSection {...legalSectionStyle} heading="6. Questions">
        <p>
          Write to <ContactLink className={CONTACT_LINK_CLASS} /> about anything
          on your bill.
        </p>
      </LegalSection>
    </LegalPage>
  );
};

export default Refunds;
