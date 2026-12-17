/**
 * Opening an issue from a list remembers the list's order and address, which
 * is what lets the issue page step through it: a row click, Enter and Space
 * each record the trail, and a Shift+click that selects does not.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { OrderedIssueRead } from '../../../api/issues';
import type { IssueCollection } from '../../../hooks/useIssueCollection';
import type { IssueContextState } from '../../../hooks/useIssueContext';
import {
  createShortcutRegistry,
  ShortcutRegistryContext,
  type ShortcutRegistry,
} from '../../../hooks/useShortcuts';
import { clearTrail, readTrail } from '../../../lib/issueTrail';
import { defaultViewState, type IssueContext } from '../../../lib/issueView';
import IssueListView from './IssueListView';
import { READY_READ } from '../../../test/readState';

const peekIssue = vi.fn();
const closePeek = vi.fn();
let peekedKey: string | null = null;

vi.mock('../../../hooks/usePeekIssue', () => ({
  usePeekIssue: () => ({ peekIssue, peekedKey, closePeek }),
}));

/** An open issue in the one team. */
const issueOf = (n: number, title: string): OrderedIssueRead => ({
  id: `iss-${String(n)}`,
  workspace_id: 'ws-1',
  team_id: 'team-1',
  key: `ENG-${String(n)}`,
  number: n,
  title,
  body: null,
  status_id: 'st-1',
  priority: 'high',
  assignee_id: null,
  label_ids: [],
  estimate: null,
  start_date: null,
  due_date: null,
  parent_id: null,
  cycle_id: null,
  project_id: null,
  progress: { total: 0, completed: 0 },
  created_by: 'user-1',
  created_at: '2026-09-17T00:00:00Z',
  updated_at: '2026-09-17T00:00:00Z',
});

const context: IssueContext = {
  statuses: [
    {
      id: 'st-1',
      name: 'Todo',
      category: 'unstarted',
      position: 0,
      team_id: 'team-1',
    },
  ],
  labels: [],
  people: [],
  projects: [],
  cycles: [],
  currentUserId: 'user-1',
};

const lists: IssueContextState = {
  context,
  forTeam: () => context,
  isLoading: false,
  read: READY_READ,
  createLabel: () => Promise.resolve(null),
};

let registry: ShortcutRegistry;

/** Mounts a three issue list at a team address with a query string. */
const renderView = () => {
  const collection: IssueCollection = {
    issues: [
      issueOf(1, 'Cache the token'),
      issueOf(2, 'Rotate the keys'),
      issueOf(3, 'Trim the logs'),
    ],
    isLoading: false,
    error: null,
    truncated: false,
    queryKey: ['issues'],
    update: vi.fn(),
  };
  render(
    <MemoryRouter initialEntries={['/w/mine/team/ENG?q=the']}>
      <ShortcutRegistryContext.Provider value={registry}>
        <Routes>
          <Route
            path="/w/mine/team/ENG"
            element={
              <IssueListView
                slug="mine"
                state={defaultViewState('list')}
                onStateChange={vi.fn()}
                collection={collection}
                lists={lists}
                scaleFor={() => 'off'}
                canEdit
              />
            }
          />
          <Route path="/w/mine/issues/:key" element={<p>Issue page</p>} />
        </Routes>
      </ShortcutRegistryContext.Provider>
    </MemoryRouter>
  );
};

/** The keys in the order the list shows them. */
const shownKeys = (): string[] =>
  screen
    .getAllByRole('listitem')
    .map((row) => row.textContent?.match(/ENG-\d+/)?.[0] ?? '');

/** Feeds one key press to the registry, as the provider's listener would. */
const press = (key: string, init: KeyboardEventInit = {}): void => {
  act(() => {
    registry.handleKey(
      new KeyboardEvent('keydown', {
        key,
        bubbles: true,
        cancelable: true,
        ...init,
      })
    );
  });
};

beforeEach(() => {
  registry = createShortcutRegistry();
  peekIssue.mockReset();
  closePeek.mockReset();
  peekedKey = null;
  clearTrail();
});

describe('IssueListView trail', () => {
  it('remembers the order and address when a row is clicked', () => {
    renderView();
    const keys = shownKeys();

    fireEvent.click(screen.getByRole('link', { name: 'Rotate the keys' }));

    expect(readTrail()).toEqual({
      slug: 'mine',
      keys,
      from: '/w/mine/team/ENG?q=the',
    });
    expect(keys).toHaveLength(3);
    expect(screen.getByText('Issue page')).toBeInTheDocument();
  });

  it('remembers the order when Enter opens the focused row', () => {
    renderView();
    const keys = shownKeys();

    press('j');
    press('Enter');

    expect(readTrail()?.keys).toEqual(keys);
    expect(screen.getByText('Issue page')).toBeInTheDocument();
  });

  it('remembers the order when Space peeks, so opening from the peek keeps it', () => {
    renderView();

    press('j');
    press(' ');

    expect(peekIssue).toHaveBeenCalled();
    expect(readTrail()?.keys).toHaveLength(3);
  });

  it('peeks once however long Space auto-repeats', () => {
    renderView();
    press('j');
    peekIssue.mockClear();

    press(' ');
    press(' ', { repeat: true });
    press(' ', { repeat: true });

    expect(peekIssue).toHaveBeenCalledTimes(1);
  });

  it('leaves the peek open after a tap of Space', () => {
    const now = vi.spyOn(Date, 'now').mockReturnValue(1000);
    renderView();
    press('j');
    closePeek.mockClear();

    press(' ');
    now.mockReturnValue(1100);
    fireEvent.keyUp(document.body, { key: ' ' });

    expect(closePeek).not.toHaveBeenCalled();
    now.mockRestore();
  });

  it('closes the peek when a held Space is released', () => {
    const now = vi.spyOn(Date, 'now').mockReturnValue(1000);
    renderView();
    press('j');
    closePeek.mockClear();

    press(' ');
    now.mockReturnValue(1500);
    fireEvent.keyUp(document.body, { key: ' ' });

    expect(closePeek).toHaveBeenCalledTimes(1);
    now.mockRestore();
  });

  it('does not treat the Space that closes a peek as a hold', () => {
    const now = vi.spyOn(Date, 'now').mockReturnValue(1000);
    renderView();
    peekedKey = shownKeys()[0] ?? null;
    press('j');
    closePeek.mockClear();

    press(' ');
    now.mockReturnValue(1500);
    fireEvent.keyUp(document.body, { key: ' ' });

    expect(closePeek).not.toHaveBeenCalled();
    now.mockRestore();
  });

  it('records nothing for a Shift+click that selects', () => {
    renderView();

    fireEvent.click(screen.getByRole('link', { name: 'Rotate the keys' }), {
      shiftKey: true,
    });

    expect(readTrail()).toBeNull();
  });
});
