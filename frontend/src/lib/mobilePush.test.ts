/**
 * Registering for push: what happens on a refusal and an older app, and that
 * sign-out lets go of the phone without ever being held up by the network.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { registerPushDevice, unregisterPushDevice } from '../api/views';
import { canUseMobilePush } from './mobile';
import {
  STOP_WAIT_MS,
  settlePhoneAccount,
  startMobilePush,
  stopMobilePush,
} from './mobilePush';

const plugin = vi.hoisted(() => ({
  checkPermissions: vi.fn(),
  requestPermissions: vi.fn(),
  addListener: vi.fn(),
  register: vi.fn(),
  removeAllDeliveredNotifications: vi.fn(),
}));

vi.mock('@capacitor/push-notifications', () => ({
  PushNotifications: plugin,
}));
vi.mock('../api/views', () => ({
  registerPushDevice: vi.fn(),
  unregisterPushDevice: vi.fn(),
}));
vi.mock('./mobile', () => ({ canUseMobilePush: vi.fn() }));

const TOKEN = 'ab'.repeat(32);

/** Runs the registration listener as the plugin would once the system answers. */
const deliverToken = (): void => {
  const call = plugin.addListener.mock.calls[0] as [
    string,
    (event: { value: string }) => void,
  ];
  call[1]({ value: TOKEN });
};

beforeEach(() => {
  localStorage.clear();
  vi.mocked(canUseMobilePush).mockReturnValue(true);
  vi.mocked(registerPushDevice).mockResolvedValue(undefined);
  vi.mocked(unregisterPushDevice).mockResolvedValue(undefined);
  plugin.checkPermissions.mockResolvedValue({ receive: 'granted' });
  plugin.requestPermissions.mockResolvedValue({ receive: 'granted' });
  plugin.addListener.mockResolvedValue({ remove: vi.fn() });
  plugin.register.mockResolvedValue(undefined);
  plugin.removeAllDeliveredNotifications.mockResolvedValue(undefined);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

describe('startMobilePush', () => {
  it('does nothing where push is unavailable', async () => {
    vi.mocked(canUseMobilePush).mockReturnValue(false);
    await startMobilePush('ws');
    expect(plugin.checkPermissions).not.toHaveBeenCalled();
  });

  it('asks once when permission was never asked', async () => {
    plugin.checkPermissions.mockResolvedValue({ receive: 'prompt' });
    await startMobilePush('ws');
    expect(plugin.requestPermissions).toHaveBeenCalledOnce();
    expect(plugin.register).toHaveBeenCalledOnce();
  });

  it('never registers after a refusal', async () => {
    plugin.checkPermissions.mockResolvedValue({ receive: 'denied' });
    await startMobilePush('ws');
    expect(plugin.requestPermissions).not.toHaveBeenCalled();
    expect(plugin.register).not.toHaveBeenCalled();
  });

  it('sends the token to the server for the open workspace', async () => {
    await startMobilePush('ws');
    deliverToken();
    expect(registerPushDevice).toHaveBeenCalledWith('ws', TOKEN);
  });
});

describe('stopMobilePush', () => {
  it('asks nothing of the server for a phone that never registered', async () => {
    await stopMobilePush();
    expect(unregisterPushDevice).not.toHaveBeenCalled();
  });

  it('lets go of the registered token and clears delivered notifications', async () => {
    await startMobilePush('ws');
    deliverToken();
    await vi.waitFor(() => {
      expect(localStorage.length).toBe(1);
    });
    await stopMobilePush();
    expect(unregisterPushDevice).toHaveBeenCalledWith('ws', TOKEN);
    await vi.waitFor(() => {
      expect(plugin.removeAllDeliveredNotifications).toHaveBeenCalledOnce();
    });
    expect(localStorage.length).toBe(0);
  });

  it('stops waiting when the server never answers', async () => {
    await startMobilePush('ws');
    deliverToken();
    await vi.waitFor(() => {
      expect(localStorage.length).toBe(1);
    });
    vi.mocked(unregisterPushDevice).mockReturnValue(
      new Promise<void>(() => undefined)
    );
    vi.useFakeTimers();
    const stopped = stopMobilePush();
    await vi.advanceTimersByTimeAsync(STOP_WAIT_MS);
    await expect(stopped).resolves.toBeUndefined();
  });
});

describe('settlePhoneAccount', () => {
  const clear = plugin.removeAllDeliveredNotifications;

  it('clears when nobody is signed in, asking nothing of the server', async () => {
    await settlePhoneAccount(null);
    expect(clear).toHaveBeenCalledOnce();
    expect(unregisterPushDevice).not.toHaveBeenCalled();
  });

  it('keeps the notifications of the account on record', async () => {
    await settlePhoneAccount('ana');
    clear.mockClear();
    await settlePhoneAccount('ana');
    expect(clear).not.toHaveBeenCalled();
  });

  it('clears for another account, and again for the first one coming back', async () => {
    await settlePhoneAccount('ana');
    await settlePhoneAccount('ben');
    await settlePhoneAccount('ana');
    expect(clear).toHaveBeenCalledTimes(3);
  });

  it('clears once for a phone registered before accounts were recorded', async () => {
    await startMobilePush('ws');
    deliverToken();
    await vi.waitFor(() => {
      expect(localStorage.length).toBe(1);
    });
    await settlePhoneAccount('ana');
    await settlePhoneAccount('ana');
    expect(clear).toHaveBeenCalledOnce();
  });

  it('keeps the registration made for the account now signed in', async () => {
    await startMobilePush('ws');
    deliverToken();
    await vi.waitFor(() => {
      expect(localStorage.length).toBe(1);
    });
    await settlePhoneAccount('ana');
    await stopMobilePush();
    expect(unregisterPushDevice).toHaveBeenCalledWith('ws', TOKEN);
  });

  it('tries again at the next start when the clearing failed', async () => {
    clear.mockRejectedValueOnce(new Error('not now'));
    await expect(settlePhoneAccount('ana')).resolves.toBeUndefined();
    await settlePhoneAccount('ana');
    expect(clear).toHaveBeenCalledTimes(2);
    await settlePhoneAccount('ana');
    expect(clear).toHaveBeenCalledTimes(2);
  });

  it('still clears where storage refuses', async () => {
    const refuse = (): never => {
      throw new DOMException('full', 'QuotaExceededError');
    };
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(refuse);
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(refuse);
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(refuse);
    await expect(settlePhoneAccount('ana')).resolves.toBeUndefined();
    expect(clear).toHaveBeenCalledOnce();
  });

  it('does nothing where push is unavailable', async () => {
    vi.mocked(canUseMobilePush).mockReturnValue(false);
    await settlePhoneAccount(null);
    expect(clear).not.toHaveBeenCalled();
  });

  it('can follow a sign-out without harm', async () => {
    await settlePhoneAccount('ana');
    await stopMobilePush();
    await expect(settlePhoneAccount(null)).resolves.toBeUndefined();
    await settlePhoneAccount('ben');
    expect(localStorage.length).toBe(1);
  });
});
