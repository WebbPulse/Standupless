/**
 * The documents a picker offers, without holding every one in the workspace:
 * the most recently edited page of the list, joined by the server's matches
 * once a term is typed, so a document of any age is found by name.
 */

import { useMemo, useRef } from 'react';
import { useQueryAuth } from '@webbpulse/auth/react';
import { usePolledQuery } from '@webbpulse/api-client/react';
import { DocumentSummaryReadArraySchema } from '../api/derivedSchemas';
import { listWorkspaceDocuments } from '../api/documents';
import { SearchReadSchema } from '../api/schemas.generated';
import { searchAll } from '../api/views';
import { searchKey, workspaceDocumentsKey } from '../lib/queryKeys';
import {
  hasIndexableTerm,
  isIssueKey,
  isPartialIssueKey,
} from '../lib/searchTerms';
import type { DocumentSummaryRead } from '../types/Api';
import { useSettled } from './useParentSearch';

/** How many recently edited documents a picker opens on. */
export const RECENT_DOCUMENTS_LIMIT = 20;

/**
 * How many matches one search reads. The server ranks a match in the body
 * level with one in the title, so this leaves room for the titles a picker
 * keeps among them.
 */
export const DOCUMENT_SEARCH_LIMIT = 50;

/** The longest term the search route accepts. */
const SEARCH_TERM_MAX = 128;

/** How often an open picker re-reads its documents. */
const DOCUMENTS_POLL_MS = 60000;

/** No documents, held once so its identity is stable. */
const NO_DOCUMENTS: DocumentSummaryRead[] = [];

/** What {@link useDocumentChoices} hands back. */
export interface DocumentChoices {
  /** Recent documents, then the search's matches not already among them. */
  documents: DocumentSummaryRead[];
  /** Whether the first page or the search for the typed term is still out. */
  isLoading: boolean;
}

/** The last matches a search answered, and the workspace they belong to. */
interface HeldMatches {
  workspaceId: string;
  documents: DocumentSummaryRead[];
}

/**
 * Whether the search route answers documents for a term. It refuses one with
 * no word long enough to index, and answers an issue key with issues alone.
 *
 * @param term - The trimmed term.
 * @returns Whether to send it.
 */
const isSearchable = (term: string): boolean =>
  hasIndexableTerm(term) && !isIssueKey(term) && !isPartialIssueKey(term);

/**
 * The documents to offer for a typed term: the first page of recently edited
 * ones at once, joined by the server's matches when typing pauses. The last
 * matches stay while the next search is read, so a row does not vanish between
 * keystrokes. A caller narrows the rows to the term itself.
 *
 * @param workspaceId - The workspace to read; an empty id reads nothing.
 * @param query - The typed text; blank offers the recent page alone.
 * @param enabled - Whether the picker is open.
 * @returns The documents and whether a read is pending.
 */
export const useDocumentChoices = (
  workspaceId: string,
  query: string,
  enabled: boolean
): DocumentChoices => {
  const auth = useQueryAuth();
  const live = enabled && workspaceId !== '';
  const typed = query.trim().slice(0, SEARCH_TERM_MAX).trim();
  const term = live && isSearchable(typed) ? typed : '';
  const settled = useSettled(term);
  const active = term !== '' && settled !== '';

  const recent = usePolledQuery(
    ({ signal }) =>
      listWorkspaceDocuments(
        workspaceId,
        { limit: RECENT_DOCUMENTS_LIMIT },
        signal
      ),
    {
      parse: DocumentSummaryReadArraySchema,
      intervalMs: DOCUMENTS_POLL_MS,
      enabled: live,
      queryKey: workspaceDocumentsKey(workspaceId),
      auth,
    }
  );
  const search = usePolledQuery(
    ({ signal }) =>
      searchAll(
        workspaceId,
        settled,
        { type: 'documents', limit: DOCUMENT_SEARCH_LIMIT },
        signal
      ),
    {
      parse: SearchReadSchema,
      intervalMs: DOCUMENTS_POLL_MS,
      enabled: active,
      queryKey: searchKey(workspaceId, settled, '', 'documents'),
      auth,
    }
  );

  const held = useRef<HeldMatches>({ workspaceId, documents: NO_DOCUMENTS });
  const answered = active ? search.data?.documents : undefined;
  if (answered !== undefined) {
    held.current = { workspaceId, documents: answered };
  }
  const found =
    active && held.current.workspaceId === workspaceId
      ? held.current.documents
      : NO_DOCUMENTS;

  const recentRows = live ? (recent.data ?? NO_DOCUMENTS) : NO_DOCUMENTS;
  const documents = useMemo(() => {
    const seen = new Set(recentRows.map((row) => row.document_id));
    return [
      ...recentRows,
      ...found.filter((row) => !seen.has(row.document_id)),
    ];
  }, [recentRows, found]);

  return {
    documents,
    isLoading:
      live &&
      (recent.isLoading ||
        (term !== '' && (settled !== term || search.isLoading))),
  };
};

export default useDocumentChoices;
