/**
 * Whether the page in view sits under the settings layout route, which is how
 * the workspace shell knows to show the grouped settings sidebar in place of
 * the app sidebar. The workspace frame sits above this layout and reads the
 * address instead, so the context serves a shell that brings its own frame.
 */

import { createContext, useContext } from 'react';

/** True under the settings layout route, false everywhere else. */
export const SettingsLayoutContext = createContext(false);

/** Whether the page in view is a settings page. */
export const useInSettings = (): boolean => useContext(SettingsLayoutContext);
