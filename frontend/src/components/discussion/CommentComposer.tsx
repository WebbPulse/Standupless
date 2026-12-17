/**
 * Writes a comment on the same rich Markdown surface as the description:
 * formatting as you type, @mention suggestions from the team's people, and
 * files placed right in the text by the paperclip, by dropping them on the box
 * or by pasting a screenshot. An image or video shows inline behind a progress
 * bar while it uploads and as itself once it lands, and any other file becomes
 * a link to it. Ctrl or Cmd Enter posts. The issue's own composer also takes
 * Ctrl or Cmd+M, which scrolls to it and puts the caret in it.
 *
 * Files upload as soon as they are added and are held out of the issue's rail
 * until the comment posts. Posting links the files the text still names to
 * the comment, and deletes the ones taken back out of it.
 *
 * The editor is its own lazily loaded chunk, so a stand in with the same shape
 * shows until it arrives.
 *
 * A new thread on an issue with a linked pull request or GitHub issue can be
 * synced as it posts. The toggle picks the one target, or opens a picker when
 * there are several, and a public repository carries a warning, because the
 * thread is published there.
 *
 * A quoted passage arrives as a request and is added after whatever is
 * already written, so quoting into a reply in progress keeps the reply.
 *
 * A composer given an anchor starts a thread pinned to that passage of the
 * description, or of the document when it posts to one. It keeps no draft, since it lives only as long as its popover.
 *
 * A composer given a document posts to that document's thread instead, with
 * `issueId` naming the document so the thread's key is shared. A document
 * thread takes no files and never syncs to GitHub, and keeps its draft on
 * the document, one per thread like an issue.
 */

import { lazyWithRecovery } from '@webbpulse/app-shell';
import type React from 'react';
import { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import {
  invalidateQueries,
  useMutationWithRefetch,
} from '@webbpulse/api-client/react';
import { LuArrowUp, LuCheck, LuGithub, LuPaperclip } from 'react-icons/lu';
import { createComment, createDocumentComment } from '../../api/discussion';
import { syncThread } from '../../api/integrations';
import { useAttachmentUploads } from '../../hooks/useAttachmentUploads';
import { useCommentDraft } from '../../hooks/useCommentDraft';
import type { QuoteRequest } from '../../hooks/useQuoteRequest';
import { useShortcut } from '../../hooks/useShortcuts';
import { dragHasFiles, filesFrom } from '../../lib/attachments';
import { cn } from '@webbpulse/ui';
import { errorMessage } from '../../lib/errors';
import type { Assignable } from '../../lib/issuePeople';
import {
  contentPath,
  embeddedAttachmentIds,
  mediaKindOf,
} from '../../lib/media';
import { rememberPreview, useMedia } from '../../lib/mediaContext';
import { submitKeysLabel } from '../../lib/platform';
import { attachmentsKey, commentsKey } from '../../lib/queryKeys';
import { PUBLIC_THREAD_WARNING, targetKey } from '../../lib/threadSync';
import { showErrorToast } from '../../lib/toast';
import { UPLOAD_CONTENT_TYPES } from '../../lib/uploads';
import type {
  CommentAnchor,
  CommentRead,
  GithubThreadTargetRead,
} from '../../types/Api';
import type { RichMarkdownHandle } from '../editor/RichMarkdownEditor';
import type { UploadFile } from '../editor/mediaNodes';
import { COMMENT_ISSUE_KEYS } from '../issues/view/propertyKeys';
import Button, { IconButton } from '../ui/button';
import Menu, { MenuItem, MenuLabel, MenuSeparator } from '../ui/menu';

const RichMarkdownEditor = lazyWithRecovery(
  () => import('../editor/RichMarkdownEditor')
);

/** Props for CommentComposer. */
export interface CommentComposerProps {
  workspaceId: string;
  issueId: string;
  /** The people a mention can name. */
  people: Assignable[];
  /** The root comment this replies to, or undefined for a new thread. */
  parentCommentId?: string;
  /** Called once the comment posted, with the comment as saved. */
  onPosted?: (comment: CommentRead) => void;
  /** Shows a Cancel button, for a reply box that can be dismissed. */
  onCancel?: () => void;
  autoFocus?: boolean;
  placeholder?: string;
  /** A smaller box, for replies inside a thread. */
  compact?: boolean;
  /** Where a new thread may be synced on GitHub; empty offers no sync. */
  threadTargets?: GithubThreadTargetRead[];
  /** Binds Ctrl or Cmd+M to jumping here, for the issue's new thread box. */
  jumpShortcut?: boolean;
  /**
   * A passage to quote, added after what is written with the caret on a new
   * line under it. Each request is applied once.
   */
  quote?: QuoteRequest | null;
  /** The passage of the description or document a new thread is pinned to. */
  anchor?: CommentAnchor;
  /** The document this posts to, in place of the issue. */
  documentId?: string;
}

/** Props for ThreadSyncToggle. */
interface ThreadSyncToggleProps {
  targets: GithubThreadTargetRead[];
  chosen: GithubThreadTargetRead | null;
  onChoose: (target: GithubThreadTargetRead | null) => void;
}

/** Turns syncing a new thread on or off, with a picker when there are several targets. */
const ThreadSyncToggle: React.FC<ThreadSyncToggleProps> = ({
  targets,
  chosen,
  onChoose,
}) => {
  const label = chosen === null ? 'Sync to GitHub' : `Syncing to ${chosen.ref}`;
  const toggleClass = cn(chosen === null ? '' : 'text-accent');
  const [only] = targets;
  if (targets.length === 1 && only !== undefined) {
    return (
      <Button
        variant="ghost"
        size="sm"
        aria-pressed={chosen !== null}
        title={`Sync this thread to ${only.ref}`}
        className={toggleClass}
        onClick={() => {
          onChoose(chosen === null ? only : null);
        }}
      >
        <LuGithub aria-hidden="true" className="h-3.5 w-3.5" />
        <span className="hidden sm:inline">{label}</span>
      </Button>
    );
  }
  return (
    <Menu
      label="Sync thread to GitHub"
      trigger={(props) => (
        <Button
          variant="ghost"
          size="sm"
          className={toggleClass}
          aria-label={label}
          {...props}
        >
          <LuGithub aria-hidden="true" className="h-3.5 w-3.5" />
          <span className="hidden sm:inline">{label}</span>
        </Button>
      )}
    >
      <MenuLabel>Sync thread to</MenuLabel>
      {targets.map((target) => (
        <MenuItem
          key={targetKey(target)}
          textValue={`${target.ref} ${target.title}`}
          onSelect={() => {
            onChoose(target);
          }}
        >
          <LuCheck
            aria-hidden="true"
            className={cn(
              'h-3.5 w-3.5',
              chosen !== null && targetKey(chosen) === targetKey(target)
                ? ''
                : 'invisible'
            )}
          />
          <span className="truncate">
            {target.ref}
            {target.title === '' ? '' : ` ${target.title}`}
          </span>
          {!target.private && (
            <span className="ml-auto text-2xs text-text-faint">Public</span>
          )}
        </MenuItem>
      ))}
      {chosen !== null && (
        <>
          <MenuSeparator />
          <MenuItem
            onSelect={() => {
              onChoose(null);
            }}
          >
            Do not sync
          </MenuItem>
        </>
      )}
    </Menu>
  );
};

/** Posts a comment, with the files its text embeds, to one issue. */
export const CommentComposer: React.FC<CommentComposerProps> = ({
  workspaceId,
  issueId,
  people,
  parentCommentId,
  onPosted,
  onCancel,
  autoFocus = false,
  placeholder = 'Leave a comment...',
  compact = false,
  threadTargets = [],
  jumpShortcut = false,
  quote = null,
  anchor,
  documentId,
}) => {
  const onDocument = documentId !== undefined;
  const [draft, setDraft] = useState('');
  const [chosenKey, setChosenKey] = useState<string | null>(null);
  const [inFlight, setInFlight] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [focused, setFocused] = useState(false);
  const editor = useRef<RichMarkdownHandle>(null);
  const picker = useRef<HTMLInputElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const uploads = useAttachmentUploads(workspaceId, issueId);
  const commentDraft = useCommentDraft(
    workspaceId,
    documentId !== undefined
      ? { kind: 'document', id: documentId }
      : { kind: 'issue', id: issueId },
    parentCommentId,
    editor,
    anchor === undefined
  );
  const { upload: sendFile } = uploads;
  const { refresh } = useMedia();
  const pendingQuote = useRef<QuoteRequest | null>(null);
  const quotedId = useRef<number | null>(null);
  pendingQuote.current = quote;

  const applyQuote = useCallback((): void => {
    const request = pendingQuote.current;
    const handle = editor.current;
    if (request === null || handle === null) return;
    if (quotedId.current === request.id) return;
    quotedId.current = request.id;
    handle.appendMarkdown(request.markdown);
    const node = box.current;
    if (node !== null && typeof node.scrollIntoView === 'function') {
      node.scrollIntoView({ block: 'nearest' });
    }
  }, []);

  const [editorReady, setEditorReady] = useState(false);

  useEffect(() => {
    if (editorReady) applyQuote();
  }, [quote, editorReady, applyQuote]);

  const { ref: draftRef } = commentDraft;
  const editorRef = useCallback(
    (handle: RichMarkdownHandle | null): void => {
      draftRef(handle);
      setEditorReady(handle !== null);
    },
    [draftRef]
  );

  useShortcut({
    keys: COMMENT_ISSUE_KEYS,
    label: 'Add a comment',
    scope: 'issue',
    group: 'Issue',
    enabled: jumpShortcut,
    handler: (event) => {
      event?.preventDefault();
      const node = box.current;
      if (node !== null && typeof node.scrollIntoView === 'function') {
        node.scrollIntoView({ block: 'center' });
      }
      editor.current?.focus();
    },
  });

  const { mutate: post, isMutating } = useMutationWithRefetch(
    (body: string, attachmentIds: string[]) =>
      documentId !== undefined
        ? createDocumentComment(workspaceId, documentId, {
            body,
            ...(parentCommentId === undefined
              ? {}
              : { parent_comment_id: parentCommentId }),
            ...(anchor === undefined || parentCommentId !== undefined
              ? {}
              : { anchor }),
          })
        : createComment(workspaceId, issueId, {
            body,
            ...(parentCommentId === undefined
              ? {}
              : { parent_comment_id: parentCommentId }),
            ...(attachmentIds.length === 0
              ? {}
              : { attachment_ids: attachmentIds }),
            ...(anchor === undefined || parentCommentId !== undefined
              ? {}
              : { anchor }),
          }),
    commentsKey(issueId)
  );

  const uploadFile = useCallback<UploadFile>(
    async (file, onProgress) => {
      const attachment = await sendFile(file, onProgress);
      rememberPreview(attachment.attachment_id, file);
      refresh();
      const kind = mediaKindOf(file.type);
      return {
        src: contentPath(workspaceId, attachment.attachment_id, issueId, kind),
        kind,
      };
    },
    [sendFile, refresh, workspaceId, issueId]
  );

  const syncTargets =
    parentCommentId === undefined && !onDocument ? threadTargets : [];
  const chosen =
    syncTargets.find((target) => targetKey(target) === chosenKey) ?? null;

  const syncPosted = (
    commentId: string,
    target: GithubThreadTargetRead
  ): void => {
    void syncThread(workspaceId, issueId, commentId, {
      repository_id: target.repository_id,
      number: target.number,
    })
      .then(() => {
        invalidateQueries(commentsKey(issueId));
      })
      .catch((failure: unknown) => {
        showErrorToast(
          errorMessage(
            failure,
            'The comment posted, but could not be synced to GitHub.'
          )
        );
      });
  };

  const canPost =
    !isMutating && !inFlight && !uploads.isUploading && draft.trim() !== '';

  const submit = (): void => {
    const body = (editor.current?.getMarkdown() ?? draft).trim();
    if (!canPost || body === '') return;
    const embedded = embeddedAttachmentIds(body);
    const linked = uploads
      .attachmentIds()
      .filter((id) => embedded.includes(id));
    void post(body, linked)
      .then((created) => {
        if (chosen !== null) syncPosted(created.comment_id, chosen);
        setChosenKey(null);
        if (!onDocument) invalidateQueries(attachmentsKey(issueId));
        uploads.settle(linked);
        commentDraft.clear();
        editor.current?.setMarkdown('');
        onPosted?.(created);
      })
      .catch((failure: unknown) => {
        showErrorToast(errorMessage(failure, 'Could not post that comment.'));
      });
  };

  const label =
    parentCommentId === undefined ? 'Write a comment' : 'Write a reply';
  const textClass = cn(
    'px-3 text-sm leading-5.5',
    compact ? 'min-h-8 pt-2 pb-1' : 'min-h-16 pt-3 pb-1'
  );

  return (
    <div
      ref={box}
      className={cn(
        'relative rounded-lg border bg-surface transition-colors duration-100',
        focused ? 'border-line-strong' : 'border-line',
        dragging ? 'border-accent bg-accent-soft/40' : ''
      )}
      onDragOver={(event) => {
        if (onDocument || !dragHasFiles(event.dataTransfer)) return;
        event.preventDefault();
        setDragging(true);
      }}
      onDragLeave={(event) => {
        if (event.currentTarget.contains(event.relatedTarget as Node | null)) {
          return;
        }
        setDragging(false);
      }}
      onDropCapture={() => {
        setDragging(false);
      }}
      onDrop={(event) => {
        if (onDocument) return;
        const files = filesFrom(event.dataTransfer);
        if (files.length === 0) return;
        event.preventDefault();
        editor.current?.insertFiles(files);
      }}
    >
      <Suspense
        fallback={
          <p className={cn(textClass, 'text-text-faint')}>{placeholder}</p>
        }
      >
        <RichMarkdownEditor
          ref={editorRef}
          value=""
          editable
          ariaLabel={label}
          placeholder={placeholder}
          autoFocus={autoFocus}
          className={textClass}
          density="compact"
          mentionPeople={people}
          {...(onDocument ? {} : { uploadFile })}
          onCommit={() => false}
          onChange={(markdown, uploading) => {
            setDraft(markdown);
            setInFlight(uploading);
            commentDraft.save(markdown);
          }}
          onSubmit={submit}
          onFocusChange={setFocused}
          selectionIssue={
            onDocument ? { issueId } : { issueId, parent: { id: issueId } }
          }
          {...(onCancel === undefined ? {} : { onCancel })}
        />
      </Suspense>

      <div className="flex items-center gap-1 px-2 pb-2">
        {!onDocument && (
          <>
            <input
              ref={picker}
              type="file"
              multiple
              hidden
              accept={UPLOAD_CONTENT_TYPES.join(',')}
              aria-label="Attach files"
              onChange={(event) => {
                editor.current?.insertFiles(
                  Array.from(event.target.files ?? [])
                );
                event.target.value = '';
              }}
            />
            <IconButton
              label="Attach files"
              size="sm"
              onClick={() => {
                picker.current?.click();
              }}
            >
              <LuPaperclip className="h-3.5 w-3.5" />
            </IconButton>
          </>
        )}
        {onDocument ? null : syncTargets.length > 0 ? (
          <ThreadSyncToggle
            targets={syncTargets}
            chosen={chosen}
            onChoose={(target) => {
              setChosenKey(target === null ? null : targetKey(target));
            }}
          />
        ) : (
          <span className="hidden text-xs text-text-faint sm:inline">
            Paste or drop images and videos
          </span>
        )}
        <div className="ml-auto flex items-center gap-1.5">
          {onCancel !== undefined && (
            <Button variant="ghost" size="sm" onClick={onCancel}>
              Cancel
            </Button>
          )}
          <span className="hidden text-2xs text-text-faint sm:inline">
            {submitKeysLabel()}
          </span>
          <Button
            variant={canPost ? 'primary' : 'secondary'}
            size="sm"
            aria-label={parentCommentId === undefined ? 'Comment' : 'Reply'}
            disabled={!canPost}
            className={compact ? '' : 'w-7 px-0'}
            onClick={submit}
          >
            {compact ? (
              parentCommentId === undefined ? (
                isMutating ? (
                  'Commenting'
                ) : (
                  'Comment'
                )
              ) : isMutating ? (
                'Replying'
              ) : (
                'Reply'
              )
            ) : (
              <LuArrowUp aria-hidden="true" className="h-3.5 w-3.5" />
            )}
          </Button>
        </div>
      </div>
      {chosen !== null && !chosen.private && (
        <p role="status" className="px-3 pb-2 text-xs text-warning">
          {PUBLIC_THREAD_WARNING}
        </p>
      )}
    </div>
  );
};

export default CommentComposer;
