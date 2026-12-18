/**
 * ESLint configuration for the frontend, extending the shared WebbPulse react
 * config. The build time prerender step and the dev proxy are Node tooling, so
 * they are typed against the Node tsconfig rather than the app's. The shared
 * `webbpulse-perf` rules see every async function `src/api` exports that makes
 * no write as a read request, so a new API wrapper is covered without editing
 * this file, while a wrapper that posts, puts, patches or deletes stays a write
 * the rules never report. `no-length-as-total` is report-only in the shared
 * presets; it is on here as a warning, so a list that renders the length of a
 * paged read as its total shows up in lint output without failing CI.
 */

import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { reactConfig } from '@webbpulse/eslint-config/react';
import reactDom from 'eslint-plugin-react-dom';
import reactHooks from 'eslint-plugin-react-hooks';
import reactRefresh from 'eslint-plugin-react-refresh';
import reactX from 'eslint-plugin-react-x';

const API_DIR = join(import.meta.dirname, 'src', 'api');

const ASYNC_EXPORT =
  /^export (?:async function (\w+)|const (\w+)\s*=\s*async\b)/gm;

const WRITE_CALL = /\.(?:post|put|patch|delete)\s*[<(]/;

const DECLARATION =
  /^(?:export )?(?:const|let|async function|function|class|interface|type|enum)\b/gm;

/**
 * The names of the async functions the API modules export that only read,
 * which are the calls that fetch from the Standupless API. A function whose
 * body posts, puts, patches or deletes is a write and is left out.
 *
 * @returns {string[]} the exported read function names, sorted.
 */
function apiRequestCallees() {
  const names = new Set();
  for (const file of readdirSync(API_DIR)) {
    if (!file.endsWith('.ts') || file.endsWith('.test.ts')) {
      continue;
    }
    const source = readFileSync(join(API_DIR, file), 'utf8');
    const starts = [...source.matchAll(DECLARATION)].map(
      (declaration) => declaration.index
    );
    for (const match of source.matchAll(ASYNC_EXPORT)) {
      const end = starts.find((start) => start > match.index) ?? source.length;
      if (!WRITE_CALL.test(source.slice(match.index, end))) {
        names.add(match[1] ?? match[2]);
      }
    }
  }
  return [...names].sort();
}

/**
 * The standards rules shared config 0.14 and 0.15 added that this codebase
 * does not meet yet: full TSDoc tags and no type assertions. STUP-957 brings
 * the code up to them and removes this list; until then they stay at the
 * level 0.13.2 held them, which is off.
 */
const DEFERRED_TO_STUP_957 = {
  'jsdoc/require-jsdoc': 'off',
  'jsdoc/require-param': 'off',
  'jsdoc/require-returns': 'off',
  'jsdoc/require-throws': 'off',
  'jsdoc/check-tag-names': 'off',
  '@typescript-eslint/consistent-type-assertions': 'off',
};

export default [
  ...reactConfig({
    project: ['./tsconfig.app.json'],
    tsconfigRootDir: import.meta.dirname,
    requestCallees: apiRequestCallees(),
    plugins: {
      'react-refresh': reactRefresh,
      'react-hooks': reactHooks,
      'react-x': reactX,
      'react-dom': reactDom,
    },
    rules: {
      ...reactX.configs['recommended-typescript'].rules,
      ...reactDom.configs.recommended.rules,
      'react-x/no-use-context': 'off',
      'react-x/no-context-provider': 'off',
      'react-x/unsupported-syntax': 'off',
      'webbpulse-perf/no-length-as-total': 'warn',
    },
  }),
  {
    rules: DEFERRED_TO_STUP_957,
  },
  {
    files: [
      'prerender.ts',
      'devProxy.ts',
      'cspHashes.ts',
      'generateApiSchemas.ts',
    ],
    languageOptions: {
      parserOptions: {
        project: ['./tsconfig.node.json'],
        tsconfigRootDir: import.meta.dirname,
      },
    },
  },
  {
    files: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
    rules: {
      '@typescript-eslint/consistent-type-imports': [
        'error',
        {
          prefer: 'type-imports',
          fixStyle: 'inline-type-imports',
          disallowTypeAnnotations: false,
        },
      ],
    },
  },
];
