/**
 * Renders Markdown written in a description or a comment as React elements,
 * from the tree {@link parseMarkdown} builds. Nothing is set as HTML, so a
 * comment cannot inject markup, and a link opens in a new tab without handing
 * the new page a reference back to this one. An issue key renders as a chip
 * with the issue's status and title, as does inline code holding nothing but
 * an issue key, the way agents often write one, and a link to a project or document of
 * the workspace as a chip with its name. Embedded images and videos, and
 * links to attached files, load through the page's media tokens. Fenced code
 * is highlighted, once the highlighter loads, and carries a copy button.
 * A collapsible section is a native `<details>`, closed until it is opened,
 * so it toggles from the keyboard as well as the caret. A GitHub alert such
 * as `> [!NOTE]` is a callout in its kind's tone, as the editor draws it.
 * A YouTube, Loom, Vimeo or Descript link alone in its paragraph plays inline.
 * A date chip such as `<2026-10-01>` shows its day in the viewer's locale.
 * LaTeX math, `$...$` inline or a `$$` block, is typeset by KaTeX once it
 * loads, with `trust` off, and shows its source when it does not parse.
 */

import React, { useMemo } from 'react';
import { LuChevronRight } from 'react-icons/lu';
import { useMentionLabel } from '../../contexts/MentionDirectoryContextDefinition';
import { useMentionMember } from '../../contexts/MentionMembersContextDefinition';
import {
  useLinkedPullRequest,
  useLinkedReference,
} from '../../hooks/useLinkedReference';
import { cn } from '@webbpulse/ui';
import { codeSpanIssueKey } from '../../lib/issueDisplay';
import { isContentPath } from '../../lib/media';
import { isMermaidLanguage } from '../../lib/mermaid';
import {
  parseMarkdown,
  type BlockNode,
  type ColumnAlignment,
  type InlineNode,
} from '../../lib/markdown';
import { AttachmentLink, MediaEmbed } from '../media/MediaEmbed';
import { VideoEmbedFrame } from '../media/VideoEmbedFrame';
import { EmojiText } from './custom-emoji';
import DateChip from './DateChip';
import HighlightedCode from './highlighted-code';
import MathFormula from './math';
import MermaidBlock from './mermaid-block';
import IssueChip from './IssueChip';
import MemberHoverTrigger from './MemberHoverCard';
import MarkdownCallout from './markdown-callout';
import ReferenceChip from './ReferenceChip';

/**
 * How tightly a body sets. `comfortable` suits a description read as a
 * document; `compact` suits the short bodies of comments and project updates,
 * set as densely as Linear sets them.
 */
export type MarkdownDensity = 'comfortable' | 'compact';

/**
 * How the rich editor breaks lines once it mounts: every space counts, and
 * code wraps rather than scrolls.
 */
const STAND_IN_CLASS = 'whitespace-break-spaces [&_pre]:whitespace-pre-wrap';

/** The spacing and line height each density sets. */
const DENSITY_CLASS: Record<MarkdownDensity, string> = {
  comfortable: 'space-y-3 leading-6',
  compact: 'space-y-2 leading-5.5',
};

/** Props for Markdown: the source text and optional classes for the wrapper. */
export interface MarkdownProps {
  source: string;
  className?: string;
  /** How tightly the body sets. Defaults to comfortable. */
  density?: MarkdownDensity;
  /** Whether this holds the rich editor's place while it loads. */
  standIn?: boolean;
}

/** A mention, shown as the handle the person uses today, opening the person's card on hover. */
const Mention: React.FC<{ handle: string }> = ({ handle }) => {
  const label = useMentionLabel(handle);
  const member = useMentionMember(handle);
  return (
    <MemberHoverTrigger person={member}>
      {(trigger) => (
        <span
          {...trigger}
          data-md={`@${handle}`}
          className="rounded-xs bg-accent-soft px-0.5 font-medium text-accent"
        >
          @{label}
        </span>
      )}
    </MemberHoverTrigger>
  );
};

/**
 * A link, drawn as a chip when it points at a project or document of the open
 * workspace and as an ordinary link opening a new tab otherwise.
 */
const MarkdownLink: React.FC<{ href: string; children: React.ReactNode }> = ({
  href,
  children,
}) => {
  const target = useLinkedReference(href);
  const pullRequest = useLinkedPullRequest(href);
  if (target !== null || pullRequest !== null) {
    return <ReferenceChip href={href}>{children}</ReferenceChip>;
  }
  return (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="text-accent underline-offset-2 hover:underline"
    >
      {children}
    </a>
  );
};

/** Renders a run of inline nodes. */
const renderInline = (nodes: InlineNode[], prefix: string): React.ReactNode[] =>
  nodes.map((node, index) => {
    const key = `${prefix}-${String(index)}`;
    switch (node.type) {
      case 'text':
        return <EmojiText key={key} value={node.value} />;
      case 'break':
        return <br key={key} />;
      case 'code': {
        const code = (
          <code
            key={key}
            className="rounded-xs bg-raised px-1 py-px font-mono text-[0.85em] text-text"
          >
            {node.value}
          </code>
        );
        const mentioned = codeSpanIssueKey(node.value);
        if (mentioned === null) return code;
        return <IssueChip key={key} issueKeyText={mentioned} fallback={code} />;
      }
      case 'strong':
        return (
          <strong key={key} className="font-semibold text-text">
            {renderInline(node.children, key)}
          </strong>
        );
      case 'em':
        return <em key={key}>{renderInline(node.children, key)}</em>;
      case 'del':
        return (
          <del key={key} className="text-text-muted">
            {renderInline(node.children, key)}
          </del>
        );
      case 'image':
      case 'video':
        return (
          <MediaEmbed
            key={key}
            kind={node.type}
            src={node.src}
            alt={node.alt}
          />
        );
      case 'link':
        if (isContentPath(node.href)) {
          return (
            <AttachmentLink key={key} href={node.href}>
              {renderInline(node.children, key)}
            </AttachmentLink>
          );
        }
        return (
          <MarkdownLink key={key} href={node.href}>
            {renderInline(node.children, key)}
          </MarkdownLink>
        );
      case 'mention':
        return <Mention key={key} handle={node.handle} />;
      case 'issue':
        return <IssueChip key={key} issueKeyText={node.key} />;
      case 'date':
        return <DateChip key={key} value={node.value} />;
      case 'math':
        return <MathFormula key={key} latex={node.latex} display={false} />;
    }
  });

/** The inline style a column's alignment sets, as the editor sets it. */
const alignmentStyle = (
  alignment: ColumnAlignment | undefined
): React.CSSProperties | undefined =>
  alignment === null || alignment === undefined
    ? undefined
    : { textAlign: alignment };

/** What every table cell wears, in the header and the body. */
const CELL_CLASS = 'border border-line px-2 py-1 text-left align-top';

/** Renders one block. */
const renderBlock = (block: BlockNode, key: string): React.ReactNode => {
  switch (block.type) {
    case 'paragraph':
      return <p key={key}>{renderInline(block.children, key)}</p>;
    case 'heading': {
      const size =
        block.level === 1
          ? 'text-lg'
          : block.level === 2
            ? 'text-base'
            : 'text-sm';
      return React.createElement(
        `h${String(Math.min(block.level + 1, 6))}`,
        { key, className: cn('font-semibold text-text', size) },
        renderInline(block.children, key)
      );
    }
    case 'code':
      if (isMermaidLanguage(block.language)) {
        return <MermaidBlock key={key} value={block.value} />;
      }
      return (
        <HighlightedCode
          key={key}
          language={block.language}
          value={block.value}
        />
      );
    case 'quote':
      return (
        <blockquote
          key={key}
          className="space-y-2 border-l-2 border-line-strong pl-3 text-text-muted"
        >
          {block.children.map((child, index) =>
            renderBlock(child, `${key}-${String(index)}`)
          )}
        </blockquote>
      );
    case 'callout':
      return (
        <MarkdownCallout key={key} kind={block.kind}>
          {block.children.map((child, index) =>
            renderBlock(child, `${key}-${String(index)}`)
          )}
        </MarkdownCallout>
      );
    case 'rule':
      return <hr key={key} className="border-line" />;
    case 'embed':
      return <VideoEmbedFrame key={key} embed={block.embed} />;
    case 'math':
      return <MathFormula key={key} latex={block.latex} display />;
    case 'details':
      return (
        <details key={key} className="group">
          <summary className="flex cursor-pointer list-none items-start gap-1 rounded-xs font-medium text-text outline-none hover:bg-raised focus-visible:ring-1 focus-visible:ring-accent [&::-webkit-details-marker]:hidden">
            <LuChevronRight
              aria-hidden="true"
              className="mt-[0.3em] h-3.5 w-3.5 shrink-0 text-text-faint transition-transform group-open:rotate-90"
            />
            <span className="min-w-0">
              {block.summary === '' ? 'Details' : block.summary}
            </span>
          </summary>
          <div className="mt-2 space-y-2 pl-4.5">
            {block.children.map((child, index) =>
              renderBlock(child, `${key}-${String(index)}`)
            )}
          </div>
        </details>
      );
    case 'table':
      return (
        <div key={key} className="overflow-x-auto">
          <table className="w-full border-collapse text-sm">
            <thead>
              <tr>
                {block.header.map((cell, column) => (
                  <th
                    key={column}
                    className={cn(CELL_CLASS, 'bg-surface font-semibold')}
                    style={alignmentStyle(block.alignments[column])}
                  >
                    {renderInline(cell, `${key}-h${String(column)}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, index) => (
                <tr key={index}>
                  {row.map((cell, column) => (
                    <td
                      key={column}
                      className={CELL_CLASS}
                      style={alignmentStyle(block.alignments[column])}
                    >
                      {renderInline(
                        cell,
                        `${key}-${String(index)}-${String(column)}`
                      )}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case 'list': {
      const items = block.items.map((item, index) => {
        const itemKey = `${key}-${String(index)}`;
        const rest = item.blocks?.map((child, position) => (
          <div key={position} className="mt-1">
            {renderBlock(child, `${itemKey}-${String(position)}`)}
          </div>
        ));
        if (item.checked === null) {
          return (
            <li key={itemKey}>
              {renderInline(item.children, itemKey)}
              {rest}
            </li>
          );
        }
        return (
          <li key={itemKey} className="flex list-none items-start gap-2">
            <input
              type="checkbox"
              checked={item.checked}
              readOnly
              disabled
              aria-label={item.checked ? 'Done' : 'Not done'}
              className="mt-1.5 h-3.5 w-3.5 shrink-0 accent-[var(--color-accent)]"
            />
            <div className="min-w-0 flex-1">
              <span
                className={item.checked ? 'text-text-muted line-through' : ''}
              >
                {renderInline(item.children, itemKey)}
              </span>
              {rest}
            </div>
          </li>
        );
      });
      const tasks = block.items.every((item) => item.checked !== null);
      return block.ordered ? (
        <ol
          key={key}
          start={block.start}
          className="list-decimal space-y-1 pl-5 marker:text-text-faint"
        >
          {items}
        </ol>
      ) : (
        <ul
          key={key}
          className={cn(
            'space-y-1',
            tasks ? 'pl-0' : 'list-disc pl-5 marker:text-text-faint'
          )}
        >
          {items}
        </ul>
      );
    }
  }
};

/** Renders Markdown as prose. */
export const Markdown: React.FC<MarkdownProps> = ({
  source,
  className = '',
  density = 'comfortable',
  standIn = false,
}) => {
  const blocks = useMemo(() => parseMarkdown(source), [source]);
  return (
    <div
      className={cn(
        'text-sm break-words text-text',
        DENSITY_CLASS[density],
        standIn && STAND_IN_CLASS,
        className
      )}
    >
      {blocks.map((block, index) => renderBlock(block, `b${String(index)}`))}
    </div>
  );
};

export default Markdown;
