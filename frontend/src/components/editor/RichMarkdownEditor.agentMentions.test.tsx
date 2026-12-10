/**
 * The @mention picker offers the workspace's agents beside a team's people,
 * marked as agents, and inserts an agent's handle like a person's.
 */

import type { Editor } from '@tiptap/core';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MentionAgentsContext } from '../../contexts/MentionMembersContextDefinition';
import type { Assignable } from '../../lib/issuePeople';
import { RichMarkdownEditor } from './RichMarkdownEditor';

/** The Tiptap editor behind a surface. */
const editorOf = (surface: HTMLElement): Editor =>
  (surface as HTMLElement & { editor: Editor }).editor;

/** Feeds text through the editor's own text input path, as typing does. */
const typeText = (editor: Editor, text: string): void => {
  act(() => {
    for (const char of text) {
      const { from, to } = editor.state.selection;
      const handled = editor.view.someProp('handleTextInput', (handle) =>
        handle(editor.view, from, to, char, () =>
          editor.state.tr.insertText(char)
        )
      );
      if (handled !== true) {
        editor.view.dispatch(editor.state.tr.insertText(char, from, to));
      }
    }
  });
};

const TYLER: Assignable = {
  user_id: 'usr-1',
  email: 'tyler@example.com',
  display_name: 'tyler',
  avatar_url: null,
};

const OMNI: Assignable = {
  user_id: 'agent-1',
  email: 'agent-agent-1@agents.invalid',
  display_name: 'omnissiah',
  avatar_url: null,
  kind: 'app',
};

/** Renders an editable surface inside a workspace with `agents`, answering its editor and change spy. */
const renderSurface = (
  agents: readonly Assignable[]
): {
  surface: HTMLElement;
  editor: Editor;
  onChange: ReturnType<typeof vi.fn>;
} => {
  const onChange = vi.fn();
  render(
    <MentionAgentsContext.Provider value={agents}>
      <RichMarkdownEditor
        value=""
        editable
        ariaLabel="Comment"
        onCommit={() => true}
        onChange={onChange}
        mentionPeople={[TYLER]}
      />
    </MentionAgentsContext.Provider>
  );
  const surface = screen.getByRole('textbox', { name: 'Comment' });
  const editor = editorOf(surface);
  act(() => {
    editor.commands.focus();
  });
  return { surface, editor, onChange };
};

describe('agents in the @mention picker', () => {
  it('offers an agent the team list lacks, marked as an agent', () => {
    const { editor } = renderSurface([OMNI]);
    typeText(editor, '@omni');
    const menu = screen.getByRole('listbox', { name: 'Mention someone' });
    const options = within(menu).getAllByRole('option');
    expect(options).toHaveLength(1);
    const [option] = options;
    expect(option).toBeDefined();
    if (option === undefined) return;
    expect(within(option).getByText('omnissiah')).toBeTruthy();
    expect(within(option).getByTestId('mention-agent').textContent).toBe(
      'Agent'
    );
  });

  it('inserts the agent handle when it is picked', () => {
    const { surface, editor, onChange } = renderSurface([OMNI]);
    typeText(editor, '@omni');
    act(() => {
      fireEvent.keyDown(surface, { key: 'Enter' });
    });
    expect(String(onChange.mock.calls.at(-1)?.[0] ?? '').trimEnd()).toBe(
      '@omnissiah'
    );
  });

  it('marks no person as an agent', () => {
    const { editor } = renderSurface([OMNI]);
    typeText(editor, '@ty');
    const menu = screen.getByRole('listbox', { name: 'Mention someone' });
    expect(within(menu).getByText('tyler')).toBeTruthy();
    expect(within(menu).queryByTestId('mention-agent')).toBeNull();
  });
});
