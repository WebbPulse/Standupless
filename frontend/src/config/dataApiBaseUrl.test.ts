/**
 * The data client base only takes a same-origin path or an https URL, so a
 * mistyped variable leaves the build on the API host rather than calling
 * somewhere else.
 */

import { describe, expect, it } from 'vitest';
import { parseDataApiBaseUrl } from './app';

const FALLBACK = 'https://api.standupless.dev/api';

describe('parseDataApiBaseUrl', () => {
  it('takes the same-origin path and trims a trailing slash', () => {
    expect(parseDataApiBaseUrl(' /api/ ', FALLBACK)).toBe('/api');
  });

  it('takes an https URL', () => {
    expect(
      parseDataApiBaseUrl('https://api.staging.standupless.dev/api', FALLBACK)
    ).toBe('https://api.staging.standupless.dev/api');
  });

  it.each([
    undefined,
    '',
    '   ',
    '//evil.example/api',
    'http://api.standupless.dev/api',
    'javascript:alert(1)',
    'api',
    '/api?x=1',
    3,
  ])('falls back for %s', (value) => {
    expect(parseDataApiBaseUrl(value, FALLBACK)).toBe(FALLBACK);
  });
});
