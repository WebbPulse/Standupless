/**
 * CloudFront resolves SPA routes itself once the API is served same-origin,
 * sending only the routes Terraform lists to their own prerendered document,
 * so that list must name every page the build prerenders.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { PRERENDERED_PAGES } from './entry';

/**
 * Reads `frontend_prerendered_paths` out of the Terraform that builds the
 * viewer-request function.
 *
 * @returns The listed routes, or an empty list when the local is missing.
 */
const terraformPrerenderedPaths = (): string[] => {
  const source = readFileSync(
    resolve(__dirname, '../../../terraform/cloudfront.tf'),
    'utf8'
  );
  const match = /frontend_prerendered_paths\s*=\s*\[([^\]]*)\]/.exec(source);
  if (!match?.[1]) return [];
  return [...match[1].matchAll(/"([^"]+)"/g)].map((entry) => entry[1] ?? '');
};

describe('frontend_prerendered_paths', () => {
  it('lists every prerendered page except the root shell', () => {
    const built = PRERENDERED_PAGES.map((page) => page.path)
      .filter((path) => path !== '/')
      .sort();
    expect(terraformPrerenderedPaths().sort()).toEqual(built);
  });
});
