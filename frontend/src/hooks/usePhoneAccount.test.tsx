/**
 * When the phone app settles whose notifications it may show: at a start, after
 * a session ends by any route, and never on an answer it could not get.
 */

import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { isMobileShell } from '../lib/mobile';
import { settlePhoneAccount } from '../lib/mobilePush';
import { usePhoneAccount } from './usePhoneAccount';

vi.mock('../lib/mobile', () => ({ isMobileShell: vi.fn() }));
vi.mock('../lib/mobilePush', () => ({ settlePhoneAccount: vi.fn() }));

interface Session {
  userId: string | undefined;
  isLoading: boolean;
  failed: boolean;
}

const LOADING: Session = { userId: undefined, isLoading: true, failed: false };
const SIGNED_OUT: Session = { ...LOADING, isLoading: false };
const UNREACHED: Session = { ...SIGNED_OUT, failed: true };
const ANA: Session = { ...SIGNED_OUT, userId: 'ana' };

/** Renders the hook for one session and answers with what changes it. */
const start = (session: Session): ((next: Session) => void) => {
  const { rerender } = renderHook(
    ({ userId, isLoading, failed }: Session) => {
      usePhoneAccount(userId, isLoading, failed);
    },
    { initialProps: session }
  );
  return rerender;
};

/** Waits out the import the hook makes before it settles anything. */
const settled = async (): Promise<void> => {
  await vi.dynamicImportSettled();
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(isMobileShell).mockReturnValue(true);
  vi.mocked(settlePhoneAccount).mockResolvedValue(undefined);
});

describe('usePhoneAccount', () => {
  it('settles on nobody at a signed out start, once the answer is in', async () => {
    const change = start(LOADING);
    await settled();
    expect(settlePhoneAccount).not.toHaveBeenCalled();
    change(SIGNED_OUT);
    await settled();
    expect(settlePhoneAccount).toHaveBeenCalledExactlyOnceWith(null);
  });

  it('settles on the account a start finds signed in', async () => {
    start(ANA);
    await settled();
    expect(settlePhoneAccount).toHaveBeenCalledExactlyOnceWith('ana');
  });

  it('settles nothing at a start that could not reach the server', async () => {
    start(UNREACHED);
    await settled();
    expect(settlePhoneAccount).not.toHaveBeenCalled();
  });

  it('settles on nobody when a session ends, even with an error', async () => {
    const change = start(ANA);
    change(UNREACHED);
    await settled();
    expect(settlePhoneAccount).toHaveBeenLastCalledWith(null);
  });

  it('settles on the next account when it changes', async () => {
    const change = start(ANA);
    change({ ...ANA, userId: 'ben' });
    await settled();
    expect(settlePhoneAccount).toHaveBeenLastCalledWith('ben');
  });

  it('does nothing in a browser', async () => {
    vi.mocked(isMobileShell).mockReturnValue(false);
    start(SIGNED_OUT);
    await settled();
    expect(settlePhoneAccount).not.toHaveBeenCalled();
  });
});
