/**
 * The create team dialog: the key it derives from the name until the person
 * edits it, the key rules the create route enforces, the sentence a taken key
 * gets, the follow-up write that carries a description the create route
 * has no field for, and the parent team picker that creates a sub-team in the
 * same call.
 */

import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ApiError } from '@webbpulse/api-client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { TeamRead } from '../../types/Api';
import CreateTeamDialog, {
  type CreateTeamDialogProps,
} from './CreateTeamDialog';
import {
  enterMobileApp,
  leaveMobileApp,
  sellingContent,
} from '../../lib/mobileAppTesting';

const network = vi.hoisted(() => ({ offline: false }));

vi.mock('../../hooks/useOffline', async (importOriginal) => ({
  ...(await importOriginal<Record<string, unknown>>()),
  useOffline: () => network.offline,
  useWritable: (permitted: boolean) => permitted && !network.offline,
}));

afterEach(() => {
  leaveMobileApp();
  network.offline = false;
});

const createTeam = vi.fn<(body: unknown) => Promise<TeamRead>>();
const updateTeam = vi.fn<(body: unknown) => Promise<TeamRead>>();

vi.mock('../../api/teams', () => ({
  createTeam: (_w: string, body: unknown) => createTeam(body),
  updateTeam: (_w: string, _t: string, body: unknown) => updateTeam(body),
}));

/** The team the create route answers with. */
const created: TeamRead = {
  id: 'team-9',
  workspace_id: 'ws-1',
  name: 'Platform',
  key_prefix: 'PLAT',
  description: null,
  estimate_scale: 'off',
  created_at: '2026-09-25T00:00:00Z',
  updated_at: '2026-09-25T00:00:00Z',
  role: 'admin',
};

/** Renders the dialog with spies for its callbacks, and any parent team props. */
const renderDialog = (
  extra: Pick<CreateTeamDialogProps, 'teams' | 'initialParentTeamId'> = {}
) => {
  const onCreated = vi.fn();
  const onClose = vi.fn();
  const user = userEvent.setup();
  render(
    <CreateTeamDialog
      workspaceId="ws-1"
      onClose={onClose}
      onCreated={onCreated}
      {...extra}
    />
  );
  return { user, onCreated, onClose };
};

beforeEach(() => {
  createTeam.mockReset();
  updateTeam.mockReset();
});

describe('the key', () => {
  it('derives from the name while the person has not edited it', async () => {
    const { user } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'Platform core');

    expect(screen.getByLabelText('Key')).toHaveValue('PC');
  });

  it('stops following the name once edited, and uppercases what is typed', async () => {
    const { user } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.clear(screen.getByLabelText('Key'));
    await user.type(screen.getByLabelText('Key'), 'plt');
    await user.type(screen.getByLabelText('Name'), ' team');

    expect(screen.getByLabelText('Key')).toHaveValue('PLT');
  });

  it('refuses a key the create route would refuse', async () => {
    const { user } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.clear(screen.getByLabelText('Key'));
    await user.type(screen.getByLabelText('Key'), '1A');

    expect(screen.getByLabelText('Key')).toHaveAttribute(
      'aria-invalid',
      'true'
    );
    expect(screen.getByText(/uppercase letter, then/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Create team' })).toBeDisabled();
  });

  it('refuses a one letter key', async () => {
    const { user } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'A');

    expect(screen.getByRole('button', { name: 'Create team' })).toBeDisabled();
  });
});

describe('the private team note', () => {
  it('names the plan on the web', () => {
    renderDialog();
    expect(screen.getByText(/Needs the Business plan/)).toBeInTheDocument();
  });

  it('sells nothing in the mobile app', () => {
    enterMobileApp();
    renderDialog();
    expect(
      screen.getByText(/Only members can see a private team/)
    ).toBeInTheDocument();
    expect(sellingContent(document.body)).toEqual([]);
  });
});

describe('submitting', () => {
  it('stays disabled until there is a name', () => {
    renderDialog();

    expect(screen.getByRole('button', { name: 'Create team' })).toBeDisabled();
  });

  it('creates the team and hands it back', async () => {
    createTeam.mockResolvedValue(created);
    const { user, onCreated } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.click(screen.getByRole('button', { name: 'Create team' }));

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalledWith(created);
    });
    expect(createTeam).toHaveBeenCalledWith({
      name: 'Platform',
      key_prefix: 'PLA',
      estimate_scale: 'off',
    });
    expect(updateTeam).not.toHaveBeenCalled();
  });

  it('writes a description with a follow-up update, since create has no field for it', async () => {
    createTeam.mockResolvedValue(created);
    updateTeam.mockResolvedValue({ ...created, description: 'Infra' });
    const { user, onCreated } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.type(screen.getByLabelText('Description (optional)'), 'Infra');
    await user.click(screen.getByRole('button', { name: 'Create team' }));

    await waitFor(() => {
      expect(updateTeam).toHaveBeenCalledWith({ description: 'Infra' });
    });
    expect(onCreated).toHaveBeenCalledWith({
      ...created,
      description: 'Infra',
    });
  });

  it('names a key another team already holds', async () => {
    createTeam.mockRejectedValue(
      new ApiError({
        status: 409,
        statusText: 'Conflict',
        body: null,
        url: '/api/workspaces/ws-1/teams',
        method: 'POST',
      })
    );
    const { user, onCreated } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.click(screen.getByRole('button', { name: 'Create team' }));

    expect(
      await screen.findByText(
        'Another team already uses PLA. Pick a different key.'
      )
    ).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();
  });

  it('shows the plan limit sentence when the workspace is full', async () => {
    createTeam.mockRejectedValue(
      new ApiError({
        status: 403,
        statusText: 'Forbidden',
        body: {
          success: false,
          status: 403,
          message:
            'This workspace has reached its free plan limit of 50 teams. Remove one to make room.',
          request_id: 'req-1',
          error_code: 'PLAN_LIMIT_REACHED',
          details: { resource: 'teams', limit: 50, plan: 'free' },
        },
        url: '/api/workspaces/ws-1/teams',
        method: 'POST',
      })
    );
    const { user, onCreated } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.click(screen.getByRole('button', { name: 'Create team' }));

    expect(
      await screen.findByText(
        'This workspace has reached its free plan limit of 50 teams. Remove one to make room.'
      )
    ).toBeInTheDocument();
    expect(onCreated).not.toHaveBeenCalled();
  });
});

describe('the parent team', () => {
  const engineering: TeamRead = {
    ...created,
    id: 'team-1',
    name: 'Engineering',
    key_prefix: 'ENG',
    parent_team_id: null,
  };
  const mobile: TeamRead = {
    ...created,
    id: 'team-2',
    name: 'Mobile',
    key_prefix: 'MOB',
    parent_team_id: 'team-1',
  };
  const teams = [engineering, mobile];

  it('defaults to none and lists the hierarchy with sub-teams unpickable', async () => {
    const { user } = renderDialog({ teams });

    const picker = screen.getByRole('button', {
      name: 'Parent team: No parent team',
    });
    await user.click(picker);

    expect(
      await screen.findByRole('option', { name: /No parent team/ })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('option', { name: /Engineering/ })
    ).not.toHaveAttribute('aria-disabled');
    expect(screen.getByRole('option', { name: /Mobile/ })).toHaveAttribute(
      'aria-disabled',
      'true'
    );
  });

  it('creates the team under the picked parent in one call, leaving estimates to it', async () => {
    createTeam.mockResolvedValue({ ...created, parent_team_id: 'team-1' });
    const { user, onCreated } = renderDialog({ teams });

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.click(
      screen.getByRole('button', { name: 'Parent team: No parent team' })
    );
    await user.click(
      await screen.findByRole('option', { name: /Engineering/ })
    );

    expect(screen.getByText('Inherited from Engineering.')).toBeInTheDocument();
    expect(screen.queryByLabelText('Estimates')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Create team' }));

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalled();
    });
    expect(createTeam).toHaveBeenCalledWith({
      name: 'Platform',
      key_prefix: 'PLA',
      parent_team_id: 'team-1',
    });
  });

  it('opens as a sub-team form with its parent picked, and can drop the parent', async () => {
    createTeam.mockResolvedValue(created);
    const { user } = renderDialog({ teams, initialParentTeamId: 'team-1' });

    expect(
      screen.getByRole('heading', { name: 'Create a sub-team' })
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Name')).toHaveFocus();
    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.click(
      screen.getByRole('button', { name: 'Parent team: Engineering' })
    );
    await user.click(
      await screen.findByRole('option', { name: /No parent team/ })
    );
    await user.click(screen.getByRole('button', { name: 'Create sub-team' }));

    await waitFor(() => {
      expect(createTeam).toHaveBeenCalledWith({
        name: 'Platform',
        key_prefix: 'PLA',
        estimate_scale: 'off',
      });
    });
  });

  it('shows no picker when there is no team to sit under', () => {
    renderDialog();

    expect(
      screen.queryByRole('button', { name: /Parent team/ })
    ).not.toBeInTheDocument();
  });
});

describe('copying settings', () => {
  const engineering: TeamRead = {
    ...created,
    id: 'team-1',
    name: 'Engineering',
    key_prefix: 'ENG',
    parent_team_id: null,
  };
  const mobile: TeamRead = {
    ...created,
    id: 'team-2',
    name: 'Mobile',
    key_prefix: 'MOB',
    parent_team_id: 'team-1',
  };
  const teams = [engineering, mobile];

  it('defaults to none and offers only top-level teams', async () => {
    const { user } = renderDialog({ teams });

    await user.click(
      screen.getByRole('button', { name: 'Copy settings from: None' })
    );

    expect(
      await screen.findByRole('option', { name: /None/ })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('option', { name: /Engineering/ })
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('option', { name: /Mobile/ })
    ).not.toBeInTheDocument();
  });

  it('creates the team with the copy source, leaving estimates to it', async () => {
    createTeam.mockResolvedValue(created);
    const { user, onCreated } = renderDialog({ teams });

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.click(
      screen.getByRole('button', { name: 'Copy settings from: None' })
    );
    await user.click(
      await screen.findByRole('option', { name: /Engineering/ })
    );

    expect(screen.getByText('Copied from Engineering.')).toBeInTheDocument();
    expect(screen.queryByLabelText('Estimates')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Create team' }));

    await waitFor(() => {
      expect(onCreated).toHaveBeenCalled();
    });
    expect(createTeam).toHaveBeenCalledWith({
      name: 'Platform',
      key_prefix: 'PLA',
      copy_settings_from_team_id: 'team-1',
    });
  });

  it('is disabled while a parent team is picked, and the parent wins', async () => {
    createTeam.mockResolvedValue(created);
    const { user } = renderDialog({ teams });

    await user.type(screen.getByLabelText('Name'), 'Platform');
    await user.click(
      screen.getByRole('button', { name: 'Copy settings from: None' })
    );
    await user.click(
      await screen.findByRole('option', { name: /Engineering/ })
    );
    await user.click(
      screen.getByRole('button', { name: 'Parent team: No parent team' })
    );
    await user.click(
      await screen.findByRole('option', { name: /Engineering/ })
    );

    expect(
      screen.getByRole('button', { name: 'Copy settings from: Engineering' })
    ).toBeDisabled();
    expect(
      screen.getByText('A sub-team takes its settings from its parent.')
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Create team' }));

    await waitFor(() => {
      expect(createTeam).toHaveBeenCalledWith({
        name: 'Platform',
        key_prefix: 'PLA',
        parent_team_id: 'team-1',
      });
    });
  });

  it('shows no copy picker when there is no team to copy', () => {
    renderDialog();

    expect(
      screen.queryByRole('button', { name: /Copy settings from/ })
    ).not.toBeInTheDocument();
  });
});

describe('offline', () => {
  it('holds the create back with the connection hint', async () => {
    network.offline = true;
    const { user } = renderDialog();

    await user.type(screen.getByLabelText('Name'), 'Platform');

    const create = screen.getByRole('button', { name: 'Create team' });
    expect(create).toBeDisabled();
    expect(create).toHaveAttribute('title', 'Changes need a connection');
    expect(createTeam).not.toHaveBeenCalled();
  });
});
