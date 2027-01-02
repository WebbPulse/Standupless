/**
 * Cursor paging when the first page changes while a later page is in flight.
 * Covers that a page read from an older first page is thrown away whether it
 * lands or fails, that reading carries on from the new first page until every
 * row is present, and that it neither stalls, repeats a read nor goes on by
 * itself once the page it replaced is in.
 */

import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { invalidateQueries } from '@webbpulse/api-client/react';
import { z } from 'zod';
import {
  useCursorPages,
  type CursorPage,
  type CursorPagesResult,
} from './useCursorPages';

vi.mock('@webbpulse/auth/react', async () => {
  const actual = await vi.importActual<typeof import('@webbpulse/auth/react')>(
    '@webbpulse/auth/react'
  );
  return {
    ...actual,
    useQueryAuth: () => ({ waitForToken: () => Promise.resolve(null) }),
  };
});

/** A read held open until the test settles it. */
interface HeldRead {
  cursor: string | undefined;
  land: (rows: string[], nextCursor: string | null) => Promise<void>;
  fail: (message: string) => Promise<void>;
}

let reads: HeldRead[] = [];
let listCount = 0;

/**
 * Starts a read and holds it open.
 *
 * @param cursor - The cursor asked for, or undefined for the first page.
 * @returns The page, once the test lands it.
 */
const read = (cursor: string | undefined): Promise<CursorPage<string>> =>
  new Promise((resolve, reject) => {
    reads.push({
      cursor,
      land: (rows, nextCursor) =>
        act(async () => {
          resolve({ rows, nextCursor });
          await Promise.resolve();
        }),
      fail: (message) =>
        act(async () => {
          reject(new Error(message));
          await Promise.resolve();
        }),
    });
  });

/** Joins pages as they come, so a page read twice shows as repeated rows. */
const merge = (held: string[], incoming: string[]): string[] => [
  ...held,
  ...incoming,
];

/**
 * Waits for the given read to start.
 *
 * @param index - Which read, counting from zero.
 * @param cursor - The cursor it must ask for.
 * @returns The read, still open.
 */
const readAt = async (
  index: number,
  cursor: string | undefined
): Promise<HeldRead> => {
  await waitFor(() => {
    expect(reads.length).toBeGreaterThan(index);
  });
  const found = reads[index];
  if (found === undefined) throw new Error(`Read ${String(index)} is missing.`);
  expect(found.cursor).toBe(cursor);
  return found;
};

/** A rendered list and the ways a test drives it. */
interface RenderedList {
  current: () => CursorPagesResult<string>;
  loadMore: () => void;
  changeFirst: () => void;
  show: (name: string) => void;
}

/**
 * Renders the hook on a list no other test has cached.
 *
 * @returns The list.
 */
const renderList = (): RenderedList => {
  listCount += 1;
  const base = `list-${String(listCount)}`;
  const { result, rerender } = renderHook(
    ({ name }: { name: string }) =>
      useCursorPages(read, merge, {
        row: z.string(),
        queryKey: [name],
        enabled: true,
        intervalMs: 600_000,
      }),
    { initialProps: { name: base } }
  );
  return {
    current: () => result.current,
    loadMore: () => {
      act(() => {
        result.current.loadMore();
      });
    },
    changeFirst: () => {
      act(() => {
        invalidateQueries([base]);
      });
    },
    show: (name) => {
      rerender({ name: name === '' ? base : `${base}-${name}` });
    },
  };
};

/**
 * Renders a list with pages one and two loaded and page three in flight.
 *
 * @returns The list and the open page three read, which is read number two.
 */
const renderWithPageThreeOpen = async (): Promise<{
  list: RenderedList;
  pageThree: HeldRead;
}> => {
  const list = renderList();
  await (await readAt(0, undefined)).land(['a1'], 'c2');
  list.loadMore();
  await (await readAt(1, 'c2')).land(['b1'], 'c3');
  expect(list.current().rows).toEqual(['a1', 'b1']);
  list.loadMore();
  return { list, pageThree: await readAt(2, 'c3') };
};

beforeEach(() => {
  reads = [];
});

describe('useCursorPages when page one changes during a later read', () => {
  it('ends with every row of three pages', async () => {
    const { list, pageThree } = await renderWithPageThreeOpen();
    list.changeFirst();
    await (await readAt(3, undefined)).land(['a2'], 'c2-new');
    await pageThree.land(['c1'], null);

    expect(list.current().rows).toEqual(['a2']);
    expect(list.current().hasMore).toBe(true);

    await (await readAt(4, 'c2-new')).land(['b2'], 'c3-new');
    expect(list.current().rows).toEqual(['a2', 'b2']);
    expect(list.current().hasMore).toBe(true);
    expect(list.current().isPaging).toBe(false);

    list.loadMore();
    await (await readAt(5, 'c3-new')).land(['c2'], null);
    expect(list.current().rows).toEqual(['a2', 'b2', 'c2']);
    expect(list.current().hasMore).toBe(false);
    expect(reads).toHaveLength(6);
  });

  it('throws the page away when the new page one has the same cursor', async () => {
    const { list, pageThree } = await renderWithPageThreeOpen();
    list.changeFirst();
    await (await readAt(3, undefined)).land(['a2'], 'c2');
    await pageThree.land(['c1'], null);
    await (await readAt(4, 'c2')).land(['b1'], 'c3');
    expect(list.current().rows).toEqual(['a2', 'b1']);
    expect(list.current().hasMore).toBe(true);
  });

  it('reads on without an error when the older read fails', async () => {
    const { list, pageThree } = await renderWithPageThreeOpen();
    list.changeFirst();
    await (await readAt(3, undefined)).land(['a2'], 'c2-new');
    await pageThree.fail('Cursor expired.');
    expect(list.current().pageError).toBeNull();
    expect(list.current().isPaging).toBe(true);

    await (await readAt(4, 'c2-new')).land(['b2'], null);
    expect(list.current().rows).toEqual(['a2', 'b2']);
    expect(list.current().pageError).toBeNull();
    expect(list.current().hasMore).toBe(false);
  });

  it('follows page one each time it changes again', async () => {
    const { list, pageThree } = await renderWithPageThreeOpen();
    list.changeFirst();
    await (await readAt(3, undefined)).land(['a2'], 'c2-second');
    list.changeFirst();
    await (await readAt(4, undefined)).land(['a3'], 'c2-third');
    await pageThree.land(['c1'], null);

    const replaced = await readAt(5, 'c2-third');
    list.changeFirst();
    await (await readAt(6, undefined)).land(['a4'], 'c2-fourth');
    await replaced.land(['b3'], null);
    expect(list.current().rows).toEqual(['a4']);

    await (await readAt(7, 'c2-fourth')).land(['b4'], null);
    expect(list.current().rows).toEqual(['a4', 'b4']);
    expect(list.current().hasMore).toBe(false);
    expect(list.current().isPaging).toBe(false);
    expect(reads).toHaveLength(8);
  });

  it('stops when the new page one is the whole list', async () => {
    const { list, pageThree } = await renderWithPageThreeOpen();
    list.changeFirst();
    await (await readAt(3, undefined)).land(['a2'], null);
    await pageThree.land(['c1'], null);
    expect(list.current().rows).toEqual(['a2']);
    expect(list.current().hasMore).toBe(false);
    expect(list.current().isPaging).toBe(false);
    expect(reads).toHaveLength(4);
  });

  it('stops and reports it when the read that replaces the page fails', async () => {
    const { list, pageThree } = await renderWithPageThreeOpen();
    list.changeFirst();
    await (await readAt(3, undefined)).land(['a2'], 'c2-new');
    await pageThree.land(['c1'], null);
    await (await readAt(4, 'c2-new')).fail('Server down.');
    expect(list.current().pageError).toEqual(new Error('Server down.'));
    expect(list.current().hasMore).toBe(true);
    expect(list.current().isPaging).toBe(false);
    expect(reads).toHaveLength(5);

    list.loadMore();
    await (await readAt(5, 'c2-new')).land(['b2'], null);
    expect(list.current().rows).toEqual(['a2', 'b2']);
  });

  it('throws the page away when the list was left and come back to', async () => {
    const { list, pageThree } = await renderWithPageThreeOpen();
    list.show('other');
    await (await readAt(3, undefined)).land(['x1'], null);
    list.show('');
    await waitFor(() => {
      expect(list.current().rows).toEqual(['a1']);
    });
    await pageThree.land(['c1'], null);
    expect(list.current().rows).toEqual(['a1']);
    expect(list.current().hasMore).toBe(true);
    await waitFor(() => {
      expect(reads.at(-1)?.cursor).toBe('c2');
    });
  });

  it('does not read on into a list with another key', async () => {
    const { list, pageThree } = await renderWithPageThreeOpen();
    list.show('other');
    await (await readAt(3, undefined)).land(['x1'], 'x2');
    await pageThree.land(['c1'], null);
    expect(list.current().rows).toEqual(['x1']);
    expect(list.current().hasMore).toBe(true);
    expect(list.current().isPaging).toBe(false);
    expect(reads).toHaveLength(4);
  });

  it('reads a page once when it is asked for twice at once', async () => {
    const list = renderList();
    await (await readAt(0, undefined)).land(['a1'], 'c2');
    act(() => {
      const { loadMore } = list.current();
      loadMore();
      loadMore();
    });
    await (await readAt(1, 'c2')).land(['b1'], null);
    expect(list.current().rows).toEqual(['a1', 'b1']);
    expect(reads).toHaveLength(2);
  });
});
