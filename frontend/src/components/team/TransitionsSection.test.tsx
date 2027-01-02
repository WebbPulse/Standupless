/**
 * The transition rules section. The distinction worth pinning is inherited
 * against set: a default row is not stored, so choosing a status against one
 * must create a rule rather than patch an id the backend does not hold, and
 * only a stored rule may be cleared back to the default.
 */

import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { StatusRead, TransitionRead } from '../../types/Api';
import TransitionsSection from './TransitionsSection';

const listTransitions = vi.fn<() => Promise<TransitionRead[]>>();
const createTransition = vi.fn<(body: unknown) => Promise<TransitionRead>>();
const updateTransition =
  vi.fn<(id: string, body: unknown) => Promise<TransitionRead>>();
const deleteTransition = vi.fn<(id: string) => Promise<void>>();
const replaceTransitions =
  vi.fn<(body: unknown) => Promise<TransitionRead[]>>();
const listStatuses = vi.fn<() => Promise<StatusRead[]>>();

vi.mock('../../api/integrations', async () => {
  const actual = await vi.importActual<typeof import('../../api/integrations')>(
    '../../api/integrations'
  );
  return {
    ...actual,
    listTransitions: () => listTransitions(),
    createTransition: (_w: string, _p: string, body: unknown) =>
      createTransition(body),
    updateTransition: (_w: string, _p: string, id: string, body: unknown) =>
      updateTransition(id, body),
    deleteTransition: (_w: string, _p: string, id: string) =>
      deleteTransition(id),
    replaceTransitions: (_w: string, _p: string, body: unknown) =>
      replaceTransitions(body),
  };
});

vi.mock('../../api/teams', async () => {
  const actual =
    await vi.importActual<typeof import('../../api/teams')>('../../api/teams');
  return { ...actual, listStatuses: () => listStatuses() };
});

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/** The statuses a rule may land an issue on. */
const statuses: StatusRead[] = [
  { id: 'st-1', name: 'Todo', category: 'unstarted', position: 0 },
  { id: 'st-2', name: 'In Progress', category: 'started', position: 1 },
  { id: 'st-3', name: 'Done', category: 'completed', position: 2 },
];

/** One rule in the shape the contract answers with. */
const rule = (over: Partial<TransitionRead> = {}): TransitionRead => ({
  transition_id: 'tr-1',
  team_id: 'proj-1',
  trigger: 'pr_merged',
  status_id: 'st-3',
  is_default: false,
  ...over,
});

const renderSection = (canEdit = true) =>
  render(
    <TransitionsSection workspaceId="ws-1" teamId="proj-1" canEdit={canEdit} />
  );

beforeEach(() => {
  listTransitions.mockReset();
  createTransition.mockReset();
  updateTransition.mockReset();
  deleteTransition.mockReset();
  replaceTransitions.mockReset();
  listStatuses.mockReset();
  listTransitions.mockResolvedValue([rule()]);
  createTransition.mockResolvedValue(rule({ transition_id: 'tr-2' }));
  updateTransition.mockResolvedValue(rule({ status_id: 'st-2' }));
  deleteTransition.mockResolvedValue(undefined);
  replaceTransitions.mockResolvedValue([rule()]);
  listStatuses.mockResolvedValue(statuses);
});

describe('the transitions section', () => {
  it('shows a row for every trigger', async () => {
    renderSection();

    expect(await screen.findByText('A pull request opens')).toBeInTheDocument();
    expect(screen.getByText('A pull request merges')).toBeInTheDocument();
    expect(
      screen.getByText('A pull request is marked ready for review')
    ).toBeInTheDocument();
    expect(
      screen.getByText('A pull request closes without merging')
    ).toBeInTheDocument();
  });

  it('marks a stored rule as set and an absent one as inherited', async () => {
    renderSection();

    expect(await screen.findByText('Set for this team')).toBeInTheDocument();
    expect(screen.getAllByText('Inherited default')).toHaveLength(3);
  });

  it('shows the release hold as off until a status is chosen, and offers only open ones', async () => {
    renderSection();

    const select = await screen.findByLabelText(
      'A release leaves the issue open'
    );
    expect(
      screen.getByText('Off unless you choose a status')
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(
        within(select)
          .getAllByRole('option')
          .map((option) => option.textContent)
      ).toEqual(['Do not move the issue', 'Todo', 'In Progress']);
    });

    await userEvent.selectOptions(select, 'st-1');

    await waitFor(() => {
      expect(createTransition).toHaveBeenCalledWith({
        trigger: 'release_held',
        status_id: 'st-1',
      });
    });
  });

  it('clears a finished status when the branch rule becomes a release hold', async () => {
    renderSection();

    const status = await screen.findByLabelText('Move the issue to');
    await waitFor(() => {
      expect(within(status).getByText('Done')).toBeInTheDocument();
    });
    await userEvent.selectOptions(status, 'st-3');
    await userEvent.selectOptions(
      screen.getByLabelText('Event'),
      'release_held'
    );

    expect(status).toHaveValue('');
  });

  it('creates a rule when a trigger has none stored', async () => {
    renderSection();

    const select = await screen.findByLabelText('A pull request opens');
    await userEvent.selectOptions(select, 'st-2');

    await waitFor(() => {
      expect(createTransition).toHaveBeenCalledWith({
        trigger: 'pr_opened',
        status_id: 'st-2',
      });
    });
    expect(updateTransition).not.toHaveBeenCalled();
  });

  it('patches a rule the team already stores', async () => {
    renderSection();

    const select = await screen.findByLabelText('A pull request merges');
    await userEvent.selectOptions(select, 'st-2');

    await waitFor(() => {
      expect(updateTransition).toHaveBeenCalledWith('tr-1', {
        status_id: 'st-2',
      });
    });
    expect(createTransition).not.toHaveBeenCalled();
  });

  it('offers going back to the default only for a stored rule', async () => {
    renderSection();

    await waitFor(() => {
      expect(
        screen.getAllByRole('button', { name: 'Use default' })
      ).toHaveLength(1);
    });

    await userEvent.click(screen.getByRole('button', { name: 'Use default' }));

    await waitFor(() => {
      expect(deleteTransition).toHaveBeenCalledWith('tr-1');
    });
  });

  it('shows a reader the rules without letting them change one', async () => {
    renderSection(false);

    expect(
      await screen.findByLabelText('A pull request merges')
    ).toBeDisabled();
    expect(
      screen.queryByRole('button', { name: 'Use default' })
    ).not.toBeInTheDocument();
  });

  it('lists a branch rule apart from the any-branch rows', async () => {
    listTransitions.mockResolvedValue([
      rule(),
      rule({ transition_id: 'tr-9', branch_pattern: 'staging' }),
    ]);
    renderSection();

    expect(await screen.findByLabelText('Merges into staging')).toHaveValue(
      'st-3'
    );
    expect(screen.getByLabelText('A pull request merges')).toHaveValue('st-3');

    await userEvent.click(
      screen.getByRole('button', { name: 'Remove Merges into staging' })
    );
    await waitFor(() => {
      expect(deleteTransition).toHaveBeenCalledWith('tr-9');
    });
  });

  it('adds a branch rule with its pattern', async () => {
    renderSection();

    await userEvent.type(await screen.findByLabelText('Target branch'), 'main');
    await userEvent.selectOptions(
      screen.getByLabelText('Move the issue to'),
      'st-3'
    );
    await userEvent.click(
      screen.getByRole('button', { name: 'Add branch rule' })
    );

    await waitFor(() => {
      expect(createTransition).toHaveBeenCalledWith({
        trigger: 'pr_merged',
        status_id: 'st-3',
        branch_pattern: 'main',
      });
    });
  });

  it('applies the recommended rules when the team has their statuses', async () => {
    listStatuses.mockResolvedValue([
      ...statuses,
      { id: 'st-4', name: 'In Review', category: 'started', position: 3 },
      { id: 'st-5', name: 'On Staging', category: 'started', position: 4 },
    ]);
    renderSection();

    const button = await screen.findByRole('button', {
      name: 'Use recommended rules',
    });
    await waitFor(() => {
      expect(button).toBeEnabled();
    });
    await userEvent.click(button);

    await waitFor(() => {
      expect(replaceTransitions).toHaveBeenCalledWith({
        rules: [
          { trigger: 'pr_opened', status_id: 'st-4' },
          { trigger: 'pr_ready_for_review', status_id: 'st-4' },
          {
            trigger: 'pr_merged',
            branch_pattern: 'staging',
            status_id: 'st-5',
          },
          { trigger: 'pr_merged', branch_pattern: 'main', status_id: 'st-3' },
        ],
      });
    });
  });

  it('saves what a merge rule waits for, and clears it when emptied', async () => {
    listTransitions.mockResolvedValue([
      rule({ branch_pattern: 'main', wait_check: 'e2e' }),
    ]);
    renderSection();

    const environment = await screen.findByLabelText(
      'Merges into main: wait for environment'
    );
    const check = screen.getByLabelText('Merges into main: wait for check');
    expect(check).toHaveValue('e2e');
    expect(
      screen.queryByRole('button', { name: 'Save' })
    ).not.toBeInTheDocument();

    await userEvent.type(environment, ' production ');
    await userEvent.clear(check);
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => {
      expect(updateTransition).toHaveBeenCalledWith('tr-1', {
        wait_environment: 'production',
        wait_check: null,
      });
    });
  });

  it('adds a merge rule that waits, and offers no wait on other events', async () => {
    renderSection();

    await userEvent.type(await screen.findByLabelText('Target branch'), 'main');
    await userEvent.type(
      screen.getByLabelText('New rule: wait for check'),
      'e2e'
    );
    await userEvent.click(
      screen.getByRole('button', { name: 'Add branch rule' })
    );

    await waitFor(() => {
      expect(createTransition).toHaveBeenCalledWith({
        trigger: 'pr_merged',
        status_id: null,
        branch_pattern: 'main',
        wait_check: 'e2e',
      });
    });

    await userEvent.selectOptions(screen.getByLabelText('Event'), 'pr_opened');
    expect(
      screen.queryByLabelText('New rule: wait for check')
    ).not.toBeInTheDocument();
  });

  it('keeps what the main rule waits for when applying the recommended rules', async () => {
    listTransitions.mockResolvedValue([
      rule({ branch_pattern: 'main', wait_environment: 'production' }),
    ]);
    listStatuses.mockResolvedValue([
      ...statuses,
      { id: 'st-4', name: 'In Review', category: 'started', position: 3 },
      { id: 'st-5', name: 'On Staging', category: 'started', position: 4 },
    ]);
    renderSection();

    const button = await screen.findByRole('button', {
      name: 'Use recommended rules',
    });
    await waitFor(() => {
      expect(button).toBeEnabled();
    });
    await userEvent.click(button);

    await waitFor(() => {
      expect(replaceTransitions).toHaveBeenCalledWith({
        rules: expect.arrayContaining([
          {
            trigger: 'pr_merged',
            branch_pattern: 'main',
            status_id: 'st-3',
            wait_environment: 'production',
          },
        ]) as unknown,
      });
    });
  });

  it('shows a reader what a rule waits for without letting them change it', async () => {
    listTransitions.mockResolvedValue([
      rule({ branch_pattern: 'main', wait_check: 'e2e' }),
    ]);
    renderSection(false);

    expect(
      await screen.findByLabelText('Merges into main: wait for check')
    ).toBeDisabled();
  });

  it('holds the recommended rules back without their statuses', async () => {
    renderSection();

    expect(
      await screen.findByRole('button', { name: 'Use recommended rules' })
    ).toBeDisabled();
  });
});
