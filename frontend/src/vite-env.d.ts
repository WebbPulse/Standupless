/// <reference types="vite/client" />

/**
 * Vite ambient type references for this app.
 */

/** The build values the bundle reads from `import.meta.env`. */
interface ImportMetaEnv {
  /** The commit the bundle was built from, empty outside CI. */
  readonly VITE_BUILD_ID?: string;
}
