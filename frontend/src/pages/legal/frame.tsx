/**
 * Standupless's dressing for the shared legal page frame from
 * `@webbpulse/app-shell/legal`: the public shell, the effective date and
 * contact address, the class names for each part, and the document title the
 * frame leaves to the product.
 */

import type {
  LegalPageProps,
  LegalSectionProps,
} from '@webbpulse/app-shell/legal';
import { useEffect } from 'react';
import PublicShell from '../../components/layout/PublicShell';
import { LEGAL_CONTACT_EMAIL, LEGAL_EFFECTIVE_DATE } from '../../lib/legal';

/** The props every Standupless legal page passes to the shared `LegalPage`. */
export const legalPageFrame = {
  effectiveDate: LEGAL_EFFECTIVE_DATE,
  contactEmail: LEGAL_CONTACT_EMAIL,
  classNames: {
    article: 'w-full max-w-2xl space-y-10',
    header: 'space-y-3',
    title:
      'text-[32px] leading-[1.15] font-semibold tracking-[-0.03em] text-text',
    summary: 'text-sm text-text-muted',
    effectiveDate: 'text-xs text-text-faint',
    body: 'space-y-8 text-sm leading-relaxed text-text-muted',
  },
  shell: (article) => (
    <PublicShell className="flex justify-center px-4 pt-16 pb-24">
      {article}
    </PublicShell>
  ),
} satisfies Omit<LegalPageProps, 'title' | 'children'>;

/** The class names every Standupless legal section passes to `LegalSection`. */
export const legalSectionStyle = {
  className: 'space-y-3',
  headingClassName: 'text-base font-semibold text-text',
  bodyClassName: 'space-y-3',
} satisfies Omit<LegalSectionProps, 'heading' | 'children'>;

/** The class names for a bulleted list inside a legal section. */
export const LEGAL_LIST_CLASS = 'list-disc space-y-2 pl-5';

/** The class names for the contact address link, in the accent colour. */
export const CONTACT_LINK_CLASS =
  'rounded-xs text-accent underline-offset-2 hover:underline';

/**
 * Shows `<title> | Standupless` as the document title while the page is
 * mounted, and puts the previous title back when it unmounts.
 *
 * @param title - The page heading.
 */
export const useLegalDocumentTitle = (title: string): void => {
  useEffect(() => {
    const previous = document.title;
    document.title = `${title} | Standupless`;
    return () => {
      document.title = previous;
    };
  }, [title]);
};
