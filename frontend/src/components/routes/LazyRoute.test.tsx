/**
 * The lazy route element: a spinner or the cold start screen until the page's
 * chunk arrives, then the page; and the idle prefetch layout, which renders
 * its child route and fetches the likely next pages once the browser is idle.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { lazyPage, type PageModule } from '../../lib/lazyPage';
import LazyRoute, { IdlePrefetch, PAGE_LOADING_LABEL } from './LazyRoute';

/** A page whose chunk arrives only when the test resolves it. */
const deferredPage = (): {
  page: ReturnType<typeof lazyPage>;
  arrive: () => void;
} => {
  let arrive: () => void = () => undefined;
  const module: PageModule = { default: () => <p>Inbox page</p> };
  const page = lazyPage(
    () =>
      new Promise<PageModule>((resolve) => {
        arrive = () => {
          resolve(module);
        };
      })
  );
  return {
    page,
    arrive: () => {
      arrive();
    },
  };
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('LazyRoute', () => {
  it('shows a spinner until the page arrives, then the page', async () => {
    const { page, arrive } = deferredPage();

    render(<LazyRoute page={page} />);

    expect(screen.getByRole('status')).toHaveTextContent(PAGE_LOADING_LABEL);
    expect(screen.queryByText('Inbox page')).not.toBeInTheDocument();
    arrive();
    expect(await screen.findByText('Inbox page')).toBeInTheDocument();
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('shows the cold start screen outside the shell', async () => {
    const { page, arrive } = deferredPage();

    render(<LazyRoute page={page} fallback="splash" />);

    expect(screen.getByTestId('boot-splash')).toHaveAttribute(
      'aria-label',
      PAGE_LOADING_LABEL
    );
    arrive();
    expect(await screen.findByText('Inbox page')).toBeInTheDocument();
  });
});

describe('IdlePrefetch', () => {
  it('renders its child route and fetches the pages once idle', async () => {
    const idle: (() => void)[] = [];
    vi.stubGlobal('requestIdleCallback', (run: () => void): number => {
      idle.push(run);
      return idle.length;
    });
    vi.stubGlobal('cancelIdleCallback', () => undefined);
    const load = vi.fn(() =>
      Promise.resolve<PageModule>({ default: () => null })
    );
    const pages = [lazyPage(load)];

    render(
      <MemoryRouter initialEntries={['/w/acme']}>
        <Routes>
          <Route element={<IdlePrefetch pages={pages} />}>
            <Route path="/w/:slug" element={<p>Workspace home</p>} />
          </Route>
        </Routes>
      </MemoryRouter>
    );

    expect(screen.getByText('Workspace home')).toBeInTheDocument();
    expect(load).not.toHaveBeenCalled();
    idle.shift()?.();
    await vi.waitFor(() => {
      expect(load).toHaveBeenCalledTimes(1);
    });
  });
});
