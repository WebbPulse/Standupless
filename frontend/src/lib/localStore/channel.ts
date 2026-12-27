/**
 * The browser's BroadcastChannel behind the store's channel interface, or a
 * channel that goes nowhere where the browser has none.
 */

import type { ChannelLike } from './types';

/** A channel that sends nothing and hears nothing. */
const silentChannel: ChannelLike = {
  post: () => undefined,
  listen: () => undefined,
  close: () => undefined,
};

/**
 * Opens a broadcast channel by name.
 *
 * @param name - The channel name; every same-origin context that opens it hears its messages.
 * @returns The channel, or a silent one where BroadcastChannel is missing.
 */
export const openBrowserChannel = (name: string): ChannelLike => {
  if (typeof globalThis.BroadcastChannel !== 'function') return silentChannel;
  const channel = new globalThis.BroadcastChannel(name);
  return {
    post: (message) => {
      channel.postMessage(message);
    },
    listen: (listener) => {
      channel.addEventListener('message', (event: MessageEvent<unknown>) => {
        listener(event.data);
      });
    },
    close: () => {
      channel.close();
    },
  };
};
