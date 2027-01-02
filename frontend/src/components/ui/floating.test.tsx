/**
 * How the menu, the popover and the dialog behave once drawn in portals: they
 * leave their parent's element, stay inside an enclosing dialog, return focus to
 * the trigger, and answer Escape, Tab and outside presses one layer at a time.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type React from 'react';
import { useState } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';
import Dialog from './dialog';
import { containsFloating } from './floating';
import { ContextMenu, Menu, MenuItem } from './menu';
import Popover from './popover';

/** A menu with one item, named by its trigger. */
const ActionsMenu: React.FC<{ onSelect?: () => void }> = ({
  onSelect = () => undefined,
}) => (
  <Menu
    label="Issue actions"
    trigger={(props) => (
      <button type="button" {...props}>
        Actions
      </button>
    )}
  >
    <MenuItem onSelect={onSelect}>Report</MenuItem>
  </Menu>
);

/** A menu whose item opens a dialog, which can open a second one. */
const MenuWithDialog: React.FC = () => {
  const [open, setOpen] = useState(false);
  const [second, setSecond] = useState(false);
  return (
    <MemoryRouter>
      <section data-testid="row">
        <ActionsMenu
          onSelect={() => {
            setOpen(true);
          }}
        />
        <Dialog
          open={open}
          onClose={() => {
            setOpen(false);
          }}
          title="Report comment"
        >
          <input aria-label="Reason" />
          <button
            type="button"
            onClick={() => {
              setSecond(true);
            }}
          >
            More
          </button>
        </Dialog>
        <Dialog
          open={second}
          onClose={() => {
            setSecond(false);
          }}
          title="Details"
        >
          <input aria-label="Details" />
        </Dialog>
      </section>
      <button type="button">After</button>
    </MemoryRouter>
  );
};

/** A dialog holding a field, a menu and nothing after it. */
const DialogWithMenu: React.FC<{ onClose: () => void }> = ({ onClose }) => (
  <MemoryRouter>
    <Dialog open onClose={onClose} title="Edit issue">
      <input aria-label="Title" />
      <ActionsMenu />
    </Dialog>
  </MemoryRouter>
);

/** A picker in a dialog, or in a second dialog opened from the first. */
const DialogWithPicker: React.FC<{ nested: boolean }> = ({ nested }) => {
  const [inner, setInner] = useState(false);
  const picker = (
    <Popover
      label="Pick"
      trigger={(props) => (
        <button type="button" {...props}>
          Open picker
        </button>
      )}
    >
      <p>Heading</p>
      <button type="button">Choice</button>
    </Popover>
  );
  return (
    <MemoryRouter>
      <Dialog open onClose={() => undefined} title="Outer">
        <button
          type="button"
          onClick={() => {
            setInner(true);
          }}
        >
          More
        </button>
        {nested ? (
          <Dialog
            open={inner}
            onClose={() => {
              setInner(false);
            }}
            title="Inner"
          >
            {picker}
          </Dialog>
        ) : (
          picker
        )}
      </Dialog>
    </MemoryRouter>
  );
};

const actions = () => screen.getByRole('button', { name: 'Actions' });

describe('a menu and the dialog it opens', () => {
  it('draws both outside the element that holds them', async () => {
    const user = userEvent.setup();
    render(<MenuWithDialog />);
    const row = screen.getByTestId('row');
    await user.click(actions());
    expect(row).not.toContainElement(screen.getByRole('menu'));
    await user.click(screen.getByRole('menuitem', { name: 'Report' }));
    expect(row).not.toContainElement(screen.getByRole('dialog'));
  });

  it.each(['click', 'keyboard'])(
    'returns focus to the trigger after Escape when opened by %s',
    async (how) => {
      const user = userEvent.setup();
      render(<MenuWithDialog />);
      if (how === 'click') {
        await user.click(actions());
        await user.click(screen.getByRole('menuitem', { name: 'Report' }));
      } else {
        actions().focus();
        await user.keyboard('{Enter}');
        await user.keyboard('{Enter}');
      }
      expect(screen.getByLabelText('Reason')).toHaveFocus();
      await user.keyboard('{Escape}');
      expect(screen.queryByRole('dialog')).toBeNull();
      expect(actions()).toHaveFocus();
    }
  );

  it('returns focus to the trigger after a press on the backdrop', async () => {
    const user = userEvent.setup();
    render(<MenuWithDialog />);
    await user.click(actions());
    await user.click(screen.getByRole('menuitem', { name: 'Report' }));
    const backdrop = screen.getByRole('dialog').parentElement as HTMLElement;
    await user.click(backdrop);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(actions()).toHaveFocus();
  });

  it('brings focus back when Tab skips past the last control', async () => {
    const user = userEvent.setup();
    render(<MenuWithDialog />);
    await user.click(actions());
    await user.click(screen.getByRole('menuitem', { name: 'Report' }));
    fireEvent.keyDown(screen.getByLabelText('Reason'), { key: 'Tab' });
    screen.getByRole('button', { name: 'After' }).focus();
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus();
    });
  });

  it('closes only the newest of two dialogs on Escape', async () => {
    const user = userEvent.setup();
    render(<MenuWithDialog />);
    await user.click(actions());
    await user.click(screen.getByRole('menuitem', { name: 'Report' }));
    await user.click(screen.getByRole('button', { name: 'More' }));
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: 'Details' })).toBeNull();
    expect(screen.getByRole('button', { name: 'More' })).toHaveFocus();
    expect(screen.getByRole('dialog')).toHaveAccessibleName('Report comment');
  });

  it('closes the menu on Tab and carries on from the trigger', async () => {
    const user = userEvent.setup();
    render(<MenuWithDialog />);
    await user.click(actions());
    await user.tab();
    expect(screen.queryByRole('menu')).toBeNull();
    expect(screen.getByRole('button', { name: 'After' })).toHaveFocus();
  });
});

describe('a menu inside a dialog', () => {
  it('stays in the dialog and closes alone on Escape', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<DialogWithMenu onClose={onClose} />);
    await user.click(actions());
    expect(screen.getByRole('dialog')).toContainElement(
      screen.getByRole('menu')
    );
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).toBeNull();
    expect(onClose).not.toHaveBeenCalled();
    expect(actions()).toHaveFocus();
  });

  it('keeps Tab inside the dialog when the menu is open on its last control', async () => {
    const user = userEvent.setup();
    render(<DialogWithMenu onClose={() => undefined} />);
    await user.click(actions());
    await user.tab();
    expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus();
    await user.tab({ shift: true });
    expect(actions()).toHaveFocus();
  });
});

describe('ContextMenu', () => {
  it('returns focus to what held it after Escape', async () => {
    const user = userEvent.setup();
    const Row: React.FC = () => {
      const [open, setOpen] = useState(false);
      return (
        <div data-testid="row">
          <button
            type="button"
            onContextMenu={() => {
              setOpen(true);
            }}
          >
            Row
          </button>
          {open && (
            <ContextMenu
              x={1}
              y={1}
              label="Row actions"
              onClose={() => {
                setOpen(false);
              }}
            >
              <MenuItem>Copy</MenuItem>
            </ContextMenu>
          )}
        </div>
      );
    };
    render(<Row />);
    const row = screen.getByRole('button', { name: 'Row' });
    row.focus();
    await user.pointer({ keys: '[MouseRight]', target: row });
    expect(screen.getByTestId('row')).not.toContainElement(
      screen.getByRole('menu')
    );
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).toBeNull();
    expect(row).toHaveFocus();
  });
});

describe('Popover', () => {
  it('leaves its row, counts as inside it, and closes on an outside press', async () => {
    const user = userEvent.setup();
    render(
      <>
        <div data-testid="row">
          <Popover
            label="Reactions"
            trigger={(props) => (
              <button type="button" {...props}>
                React
              </button>
            )}
          >
            <button type="button">Thumbs up</button>
          </Popover>
        </div>
        <p>Elsewhere</p>
      </>
    );
    await user.click(screen.getByRole('button', { name: 'React' }));
    const row = screen.getByTestId('row');
    const choice = screen.getByRole('button', { name: 'Thumbs up' });
    expect(row).not.toContainElement(choice);
    expect(containsFloating(row, choice)).toBe(true);
    expect(containsFloating(row, screen.getByText('Elsewhere'))).toBe(false);

    await user.click(choice);
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    await user.click(screen.getByText('Elsewhere'));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it.each([
    { where: 'a dialog', nested: false, title: 'Outer' },
    { where: 'a second dialog', nested: true, title: 'Inner' },
  ])(
    'closes alone on Escape in $where after a press on its heading',
    async ({ nested, title }) => {
      const user = userEvent.setup();
      render(<DialogWithPicker nested={nested} />);
      if (nested)
        await user.click(screen.getByRole('button', { name: 'More' }));
      await user.click(screen.getByRole('button', { name: 'Open picker' }));
      await user.click(screen.getByText('Heading'));
      await user.keyboard('{Escape}');
      expect(screen.queryByText('Heading')).toBeNull();
      expect(screen.getByRole('dialog', { name: title })).toBeInTheDocument();
    }
  );
});
