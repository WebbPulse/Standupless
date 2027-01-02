/**
 * The slim 40px bar at the top of every page: the title on the left, the actions on
 * the right, and an optional second row for filters. The same bar carries the
 * phone menu button, so it is the one place the page and the shell meet.
 *
 * Pages put their filter chips in a {@link FilterRow} inside the toolbar. On a
 * desktop the row dissolves into the toolbar and wraps with it; below the `sm`
 * breakpoint it takes the toolbar's full width and scrolls sideways in one
 * line, so a long set of filters never pushes the page wider than the phone.
 *
 * Below `sm` the bar grows instead of squeezing: the title keeps a readable
 * width, and actions that no longer fit beside it move to a line of their own.
 * An accessory can take a full line there with {@link PHONE_FULL_LINE_CLASS}.
 */

import type React from 'react';
import { cn } from '@webbpulse/ui';
import { useTruncationTooltip } from './truncated-text';

/** The classes that let the bar grow a second line on a phone. */
export const PHONE_BAR_CLASS =
  'max-sm:h-auto max-sm:min-h-topbar max-sm:flex-wrap max-sm:gap-x-2 max-sm:gap-y-1';

/** The classes that keep a title readable on a phone, whatever sits beside it. */
export const PHONE_TITLE_CLASS = 'max-sm:flex-[1_1_5.5rem]';

/** The classes that give a title accessory the bar's last line to itself on a phone. */
export const PHONE_FULL_LINE_CLASS =
  'max-sm:order-last max-sm:basis-full max-sm:pb-1.5';

/** Props for PageHeader: the title, the actions and an optional toolbar row. */
export interface PageHeaderProps {
  title: React.ReactNode;
  /** Buttons on the right of the title. */
  actions?: React.ReactNode;
  /** A second row under the title, for filters and view switches. */
  toolbar?: React.ReactNode;
  /** A control right after the title, such as the favorite star, kept out of the heading's name. */
  titleAccessory?: React.ReactNode;
  /** Something before the title, such as a breadcrumb or a glyph. */
  leading?: React.ReactNode;
  /** The heading level. Pages use 1; sections inside a page use 2. */
  level?: 1 | 2;
  className?: string;
}

/** A page's top bar. */
export const PageHeader: React.FC<PageHeaderProps> = ({
  title,
  actions,
  toolbar,
  leading,
  titleAccessory,
  level = 1,
  className = '',
}) => {
  const Heading = level === 1 ? 'h1' : 'h2';
  const titleTip = useTruncationTooltip<HTMLHeadingElement>();
  return (
    <header className={cn('border-b border-line', className)}>
      <div
        className={cn(
          'flex h-topbar items-center gap-3 px-4 lg:px-6',
          PHONE_BAR_CLASS
        )}
      >
        {leading}
        <div className="flex min-w-0 flex-1 items-center gap-1 max-sm:contents">
          <Heading
            ref={titleTip.ref}
            className={cn(
              'min-w-0 truncate text-sm font-medium',
              titleAccessory === undefined && 'flex-1',
              PHONE_TITLE_CLASS
            )}
            {...titleTip.handlers}
          >
            {title}
          </Heading>
          {titleAccessory}
        </div>
        {titleTip.tip}
        {actions !== undefined && (
          <div className="flex shrink-0 items-center gap-1.5 max-sm:ml-auto">
            {actions}
          </div>
        )}
      </div>
      {toolbar !== undefined && (
        <div className="flex min-h-10 flex-wrap items-center gap-2 border-t border-line px-4 py-1.5 lg:px-6">
          {toolbar}
        </div>
      )}
    </header>
  );
};

/** Props for FilterRow: the filter controls and any extra classes. */
export interface FilterRowProps {
  children: React.ReactNode;
  className?: string;
}

/** The classes that keep a filter row in one sideways scrolling line on a phone. */
export const FILTER_ROW_CLASS =
  'flex items-center gap-1.5 max-sm:w-full max-sm:overflow-x-auto max-sm:overscroll-x-contain max-sm:[scrollbar-width:none] max-sm:*:shrink-0 sm:contents';

/** A page header's filter chips, in one sideways scrolling line on a phone. */
export const FilterRow: React.FC<FilterRowProps> = ({
  children,
  className,
}) => (
  <div data-filter-row="" className={cn(FILTER_ROW_CLASS, className)}>
    {children}
  </div>
);

export default PageHeader;
