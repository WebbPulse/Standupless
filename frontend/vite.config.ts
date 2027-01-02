/**
 * Vite build configuration. Every dependency lands in one `vendor` chunk except
 * five that load on demand: the emoji dataset, which the reaction picker
 * imports on first open, the rich text editor, which loads when a description
 * is shown, the syntax highlighter, which loads with the first code block, the
 * Mermaid diagram renderer, which loads with the first diagram, and KaTeX,
 * which loads with the first equation. Each stays a chunk of its own rather
 * than weighing down every page. The app's own modules a first load needs are
 * gathered into the entry chunk as one `shell` group, so the pages that load
 * on demand do not scatter the shell across dozens of small preloaded chunks.
 * After the bundle is written, the public pages are prerendered to static HTML.
 * The dev server proxies `/api` to the backend `VITE_BACKEND` names.
 */

import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react-swc';
import { defineConfig, loadEnv, type Plugin } from 'vite';
import { apiProxy, devWatch } from './devProxy.ts';
import { prerender } from './prerender.ts';
import { withBootRefresh } from './src/lib/bootRefreshScript.ts';

/** The merged OpenAPI document the backend commits and its tests keep current. */
const OPENAPI_SOURCE = fileURLToPath(
  new URL('../backend/openapi.json', import.meta.url)
);

/** Where the document is published on the site's own origin. */
const OPENAPI_PATH = 'openapi.json';

/**
 * Publishes the committed OpenAPI document beside the app.
 *
 * Each deployed function serves only its own slice of the API, so no live route
 * holds the whole surface. The committed file is the merged spec, and a backend
 * test fails when it drifts, so shipping it as a static asset gives the public
 * one current document with no extra infrastructure.
 */
const openapiDocument = (): Plugin => ({
  name: 'standupless-openapi-document',
  configureServer(server) {
    server.middlewares.use(`/${OPENAPI_PATH}`, (_request, response) => {
      response.setHeader('Content-Type', 'application/json');
      response.end(readFileSync(OPENAPI_SOURCE));
    });
  },
  generateBundle() {
    this.emitFile({
      type: 'asset',
      fileName: OPENAPI_PATH,
      source: readFileSync(OPENAPI_SOURCE),
    });
  },
});

/**
 * The app id of the mobile app the deployed environment links to. Staging's
 * app installs beside production's under its own id.
 */
const DEFAULT_MOBILE_APP_ID = 'dev.standupless.app';

/** The site paths the mobile apps open instead of the browser. */
const MOBILE_LINK_PATH = '/w/*/issues/*';

/** Reads one build variable, treating blank as unset. */
const buildVariable = (name: string): string | undefined => {
  const value = process.env[name]?.trim();
  return value === undefined || value === '' ? undefined : value;
};

/**
 * Builds the Apple app site association document, which lets the iOS app open
 * issue links as universal links and share passkeys and saved passwords with
 * the site. Returns null until the Apple team id is known.
 */
const appleAppSiteAssociation = (
  teamId: string | undefined,
  appId: string
): string | null => {
  if (teamId === undefined) return null;
  if (!/^[A-Z0-9]{10}$/.test(teamId)) {
    throw new Error(`STANDUPLESS_APPLE_TEAM_ID is not a team id: ${teamId}`);
  }
  const app = `${teamId}.${appId}`;
  return `${JSON.stringify(
    {
      applinks: {
        details: [{ appIDs: [app], components: [{ '/': MOBILE_LINK_PATH }] }],
      },
      webcredentials: { apps: [app] },
    },
    null,
    2
  )}\n`;
};

/**
 * Builds the Digital Asset Links document, which verifies the Android app's
 * App Links for issue pages and shares saved credentials and passkeys with
 * the site. Returns null until a signing certificate fingerprint is known.
 */
const assetLinks = (
  fingerprints: string | undefined,
  appId: string
): string | null => {
  if (fingerprints === undefined) return null;
  const list = fingerprints
    .split(',')
    .map((entry) => entry.trim().toUpperCase())
    .filter((entry) => entry !== '');
  for (const entry of list) {
    if (!/^([0-9A-F]{2}:){31}[0-9A-F]{2}$/.test(entry)) {
      throw new Error(
        `STANDUPLESS_ANDROID_CERT_SHA256 holds a value that is not a SHA-256 fingerprint: ${entry}`
      );
    }
  }
  if (list.length === 0) return null;
  return `${JSON.stringify(
    [
      {
        relation: [
          'delegate_permission/common.handle_all_urls',
          'delegate_permission/common.get_login_creds',
        ],
        target: {
          namespace: 'android_app',
          package_name: appId,
          sha256_cert_fingerprints: list,
        },
      },
    ],
    null,
    2
  )}\n`;
};

/**
 * Publishes the mobile app association documents under `/.well-known/`. Each
 * one is written only when its identifiers are set for the environment, so a
 * build never claims an app the stores do not hold yet.
 */
const mobileAssociations = (): Plugin => ({
  name: 'standupless-mobile-associations',
  generateBundle() {
    const appId =
      buildVariable('STANDUPLESS_MOBILE_APP_ID') ?? DEFAULT_MOBILE_APP_ID;
    const apple = appleAppSiteAssociation(
      buildVariable('STANDUPLESS_APPLE_TEAM_ID'),
      appId
    );
    if (apple !== null) {
      this.emitFile({
        type: 'asset',
        fileName: '.well-known/apple-app-site-association',
        source: apple,
      });
    }
    const android = assetLinks(
      buildVariable('STANDUPLESS_ANDROID_CERT_SHA256'),
      appId
    );
    if (android !== null) {
      this.emitFile({
        type: 'asset',
        fileName: '.well-known/assetlinks.json',
        source: android,
      });
    }
  },
});

/**
 * The rich text editor's dependencies. They go in their own chunk, loaded only
 * when a description is shown, so the vendor chunk every page loads stays lean.
 * The vendor group is captured first so shared dependencies such as React stay
 * in vendor rather than being pulled into the editor chunk.
 */
const EDITOR_MODULES =
  /node_modules[\\/](@tiptap|prosemirror-[^\\/]+|marked|linkifyjs|orderedmap|rope-sequence|w3c-keyname|@floating-ui|fast-equals|use-sync-external-store)[\\/]/;

/**
 * The syntax highlighter and its languages. They load on demand the first time
 * a code block is shown, so they stay out of both the vendor chunk and the
 * editor chunk and land in the lazy chunk that imports them.
 */
const HIGHLIGHT_MODULES =
  /node_modules[\\/](lowlight|highlight\.js|devlop)[\\/]/;

/**
 * The highlighter's core, which the editor's code block and the language chunk
 * both import. It is a small chunk of its own so neither carries a copy.
 */
const HIGHLIGHT_CORE = /node_modules[\\/]highlight\.js[\\/]lib[\\/]core\.js$/;

/**
 * KaTeX, the equation renderer. It loads on demand with its stylesheet and
 * fonts the first time an equation is shown, so it stays out of the vendor
 * chunk and lands in the lazy chunk that imports it.
 */
const MATH_MODULES = /node_modules[\\/]katex[\\/]/;

/** The installed packages, beside this config. */
const NODE_MODULES = fileURLToPath(new URL('./node_modules/', import.meta.url));

/** The packages one installed package depends on, or none when it cannot be read. */
const packageDependencies = (name: string): string[] => {
  try {
    const manifest = JSON.parse(
      readFileSync(`${NODE_MODULES}${name}/package.json`, 'utf8')
    ) as {
      dependencies?: Record<string, string>;
      optionalDependencies?: Record<string, string>;
      peerDependencies?: Record<string, string>;
    };
    return Object.keys({
      ...manifest.dependencies,
      ...manifest.optionalDependencies,
      ...manifest.peerDependencies,
    });
  } catch {
    return [];
  }
};

/** Every package reachable from some roots through their dependencies. */
const dependencyClosure = (roots: string[]): Set<string> => {
  const seen = new Set<string>();
  const queue = [...roots];
  for (let name = queue.pop(); name !== undefined; name = queue.pop()) {
    if (seen.has(name)) continue;
    seen.add(name);
    queue.push(...packageDependencies(name));
  }
  return seen;
};

/** The packages the diagram renderer is imported from: Mermaid and its plugins. */
const MERMAID_ROOTS = [
  'mermaid',
  '@mermaid-js/plugin-hand-drawn',
  '@mermaid-js/plugin-math',
];

/**
 * The packages only the diagram renderer brings in. Mermaid and everything it
 * alone depends on load on demand the first time a diagram is shown, so they
 * stay out of the vendor and editor chunks and land in the lazy chunks that
 * import them. A package the app also reaches some other way stays where it
 * was.
 */
const mermaidOnlyPackages = (): Set<string> => {
  const app = JSON.parse(
    readFileSync(
      fileURLToPath(new URL('./package.json', import.meta.url)),
      'utf8'
    )
  ) as { dependencies?: Record<string, string> };
  const others = dependencyClosure(
    Object.keys(app.dependencies ?? {}).filter(
      (name) => !MERMAID_ROOTS.includes(name)
    )
  );
  const mermaid = dependencyClosure(MERMAID_ROOTS);
  return new Set([...mermaid].filter((name) => !others.has(name)));
};

const MERMAID_ONLY = mermaidOnlyPackages();

/** The package a module id belongs to, by its innermost `node_modules`. */
const packageOf = (id: string): string | null => {
  const path = id.replaceAll('\\', '/');
  const index = path.lastIndexOf('/node_modules/');
  if (index === -1) return null;
  const parts = path.slice(index + '/node_modules/'.length).split('/');
  const [first, second] = parts;
  if (first === undefined) return null;
  return first.startsWith('@') && second !== undefined
    ? `${first}/${second}`
    : first;
};

/** Whether a module belongs to the diagram renderer alone. */
const isMermaidModule = (id: string): boolean => {
  if (id.replaceAll('\\', '/').includes('/node_modules/mermaid/')) return true;
  const name = packageOf(id);
  return name !== null && MERMAID_ONLY.has(name);
};

/**
 * Writes the early session refresh into the app shell, so a workspace page
 * restores its session while its bundle downloads.
 */
const bootRefresh = (apiUrl: string | undefined): Plugin => ({
  name: 'standupless-boot-refresh',
  transformIndexHtml: {
    order: 'pre',
    handler: (html) => withBootRefresh(html, apiUrl),
  },
});

export default defineConfig(({ mode }) => {
  const env = { ...loadEnv(mode, process.cwd(), ''), ...process.env };
  const watch = devWatch(env);
  return {
    define: {
      'import.meta.env.VITE_BUILD_ID': JSON.stringify(
        buildVariable('VITE_BUILD_ID') ?? buildVariable('GITHUB_SHA') ?? ''
      ),
    },
    plugins: [
      react(),
      tailwindcss(),
      openapiDocument(),
      mobileAssociations(),
      bootRefresh(env.VITE_API_URL),
      prerender(),
    ],
    server: {
      port: 4000,
      proxy: apiProxy(env),
      ...(watch === undefined ? {} : { watch }),
    },
    preview: {
      allowedHosts: ['standupless.dev', 'staging.standupless.dev'],
    },
    build: {
      sourcemap: 'hidden',
      rollupOptions: {
        output: {
          codeSplitting: {
            groups: [
              {
                name: 'vendor',
                test: (id: string) =>
                  id.includes('node_modules') &&
                  !id.includes('emojibase-data') &&
                  !EDITOR_MODULES.test(id) &&
                  !HIGHLIGHT_MODULES.test(id) &&
                  !MATH_MODULES.test(id) &&
                  !isMermaidModule(id),
                priority: 2,
              },
              {
                name: 'editor',
                test: (id: string) =>
                  EDITOR_MODULES.test(id) && !isMermaidModule(id),
                priority: 1,
              },
              {
                name: 'highlight-core',
                test: HIGHLIGHT_CORE,
                priority: 3,
              },
              {
                name: 'shell',
                tags: ['$initial'],
                priority: 0,
              },
            ],
          },
        },
      },
      chunkSizeWarningLimit: 600,
    },
  };
});
