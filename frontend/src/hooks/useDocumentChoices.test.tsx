/**
 * The documents a picker offers: one bounded page of recent ones for an empty
 * query, and the server's matches joined to it once a term settles, with no
 * request for a term the search route would refuse or answer without documents.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { listWorkspaceDocuments } from '../api/documents';
import { searchAll } from '../api/views';
import type { DocumentSummaryRead } from '../types/Api';
import {
  DOCUMENT_SEARCH_LIMIT,
  RECENT_DOCUMENTS_LIMIT,
  useDocumentChoices,
} from './useDocumentChoices';

vi.mock('@webbpulse/auth/react', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useQueryAuth: () => ({}),
}));

vi.mock('../api/documents', () => ({ listWorkspaceDocuments: vi.fn() }));
vi.mock('../api/views', () => ({ searchAll: vi.fn() }));

const listMock = vi.mocked(listWorkspaceDocuments);
const searchMock = vi.mocked(searchAll);

/** A document summary with the given id and title. */
const doc = (id: string, title: string): DocumentSummaryRead => ({
  document_id: id,
  workspace_id: 'ws-1',
  parent_kind: 'project',
  parent_id: 'p-1',
  parent_name: 'Launch',
  title,
  author_id: 'u-1',
  updated_by: 'u-1',
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
  can_edit: true,
  can_delete: true,
});

/** A search answer holding documents alone. */
const found = (
  ...documents: DocumentSummaryRead[]
): Awaited<ReturnType<typeof searchAll>> => ({
  results: [],
  documents,
  projects: [],
  initiatives: [],
  comments: [],
});

/** Renders the hook with a query and an open flag to change. */
const renderChoices = (query: string, enabled = true) =>
  renderHook(
    (props: { query: string; enabled: boolean }) =>
      useDocumentChoices('ws-1', props.query, props.enabled),
    { initialProps: { query, enabled } }
  );

/** Lets a settled term and its answer land. */
const settle = async (): Promise<void> => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 250));
  });
};

beforeEach(() => {
  listMock.mockReset();
  listMock.mockResolvedValue([doc('d-1', 'Release plan')]);
  searchMock.mockReset();
  searchMock.mockResolvedValue(found());
});

describe('useDocumentChoices', () => {
  it('reads one bounded page for an empty query', async () => {
    const { result } = renderChoices('');

    await waitFor(() => {
      expect(result.current.documents).toHaveLength(1);
    });
    expect(result.current.isLoading).toBe(false);
    expect(listMock.mock.calls.map((call) => call[1])).toEqual([
      { limit: RECENT_DOCUMENTS_LIMIT },
    ]);
    expect(searchMock).not.toHaveBeenCalled();
  });

  it('joins the matches of a typed term to the recent page, each once', async () => {
    searchMock.mockResolvedValue(
      found(doc('d-1', 'Release plan'), doc('d-old', 'Ancient release'))
    );
    const { result, rerender } = renderChoices('');
    rerender({ query: ' rel', enabled: true });
    rerender({ query: ' release ', enabled: true });
    expect(result.current.isLoading).toBe(true);

    await waitFor(() => {
      expect(result.current.documents.map((row) => row.document_id)).toEqual([
        'd-1',
        'd-old',
      ]);
    });
    expect(result.current.isLoading).toBe(false);
    expect(searchMock.mock.calls.map((call) => call.slice(0, 3))).toEqual([
      ['ws-1', 'release', { type: 'documents', limit: DOCUMENT_SEARCH_LIMIT }],
    ]);
  });

  it('keeps the last matches while the next term is searched', async () => {
    searchMock.mockResolvedValueOnce(found(doc('d-old', 'Ancient plan')));
    const { result, rerender } = renderChoices('ancient');
    await waitFor(() => {
      expect(result.current.documents).toHaveLength(2);
    });

    searchMock.mockReturnValue(new Promise(() => undefined));
    rerender({ query: 'ancient pl', enabled: true });
    await settle();

    expect(searchMock).toHaveBeenCalledTimes(2);
    expect(result.current.isLoading).toBe(true);
    expect(result.current.documents.at(-1)?.document_id).toBe('d-old');
  });

  it.each(['a', 'ENG-12', 'ENG-'])(
    'offers the recent page alone for %s',
    async (query) => {
      const { result } = renderChoices(query);
      await settle();

      expect(result.current.documents).toHaveLength(1);
      expect(result.current.isLoading).toBe(false);
      expect(searchMock).not.toHaveBeenCalled();
    }
  );

  it('reads nothing while the picker is closed', async () => {
    const { result } = renderChoices('release', false);
    await settle();

    expect(result.current).toEqual({ documents: [], isLoading: false });
    expect(listMock).not.toHaveBeenCalled();
    expect(searchMock).not.toHaveBeenCalled();
  });
});
