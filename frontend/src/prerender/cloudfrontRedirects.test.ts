/**
 * CloudFront Functions hand over query string keys and values still
 * percent-encoded, so the host redirects have to join them back verbatim.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { runInNewContext } from 'node:vm';
import { describe, expect, it } from 'vitest';

interface QueryValue {
  value: string;
  multiValue?: { value: string }[];
}

interface RedirectCase {
  template: string;
  entryPoint: string;
  variables: Record<string, string>;
  host: string;
  target: string;
}

const REDIRECTS: RedirectCase[] = [
  {
    template: 'com_redirect.js.tftpl',
    entryPoint: 'handler',
    variables: { target_domain: 'standupless.dev' },
    host: 'www.standupless.com',
    target: 'https://standupless.dev',
  },
  {
    template: 'app_handler.js.tftpl',
    entryPoint: 'appHandler',
    variables: { domain: 'staging.standupless.dev' },
    host: 'www.staging.standupless.dev',
    target: 'https://staging.standupless.dev',
  },
];

/**
 * Renders a viewer-request template and reads where it redirects a request.
 *
 * @param redirect - The template, its variables and the host to request.
 * @param querystring - The query string as CloudFront presents it.
 * @returns The Location the function answers with.
 */
const redirectLocation = (
  redirect: RedirectCase,
  querystring: Record<string, QueryValue>
): unknown => {
  const source = readFileSync(
    resolve(
      __dirname,
      '../../../terraform/cloudfront_functions',
      redirect.template
    ),
    'utf8'
  )
    .replace(/\$\{jsonencode\([^\n]*\)\}/g, '{}')
    .replace(/\$\{(\w+)\}/g, (_, name: string) => {
      const value = redirect.variables[name];
      if (value === undefined) throw new Error(`No value for ${name}`);
      return value;
    });
  const event = {
    request: {
      uri: '/x',
      headers: { host: { value: redirect.host } },
      querystring,
    },
  };
  return runInNewContext(
    `${source}\n${redirect.entryPoint}(event).headers.location.value;`,
    { event }
  );
};

describe.each(REDIRECTS)('$template', (redirect) => {
  it('keeps an encoded value encoded once', () => {
    expect(
      redirectLocation(redirect, {
        redirect_uri: { value: 'https%3A%2F%2Fexample.test%2Fcb%3Fa%3D1%262' },
      })
    ).toBe(
      `${redirect.target}/x?redirect_uri=https%3A%2F%2Fexample.test%2Fcb%3Fa%3D1%262`
    );
  });

  it('keeps an encoded key and every repeated value as sent', () => {
    expect(
      redirectLocation(redirect, {
        'tag%5B%5D': {
          value: 'a%20b',
          multiValue: [{ value: 'a%20b' }, { value: 'c+d' }],
        },
      })
    ).toBe(`${redirect.target}/x?tag%5B%5D=a%20b&tag%5B%5D=c+d`);
  });

  it('adds no question mark without a query string', () => {
    expect(redirectLocation(redirect, {})).toBe(`${redirect.target}/x`);
  });
});
