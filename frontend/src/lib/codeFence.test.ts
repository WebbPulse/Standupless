/**
 * Holds the fence rules to Markdown's: a fence closes only at a line of the
 * same character that is at least as long, and a written fence is always
 * longer than any run of its character inside the code.
 */

import { describe, expect, it } from 'vitest';
import { closesFence, fencedCode, openingFence } from './codeFence';

describe('openingFence', () => {
  it.each([
    ['```', '```', ''],
    ['````ts', '````', 'ts'],
    ['  ~~~~~ objective-c ', '~~~~~', 'objective-c'],
    ['```c#', '```', 'c#'],
    ['\t```ts', '```', 'ts'],
    ['```ts title="a b"', '```', 'ts'],
    ['~~~a`b', '~~~', 'a`b'],
  ])('reads %s', (line, mark, language) => {
    expect(openingFence(line)).toEqual({ mark, language });
  });

  it.each(['``', '    ```', '```a```', 'a ```'])('leaves %s alone', (line) => {
    expect(openingFence(line)).toBeNull();
  });
});

describe('closesFence', () => {
  it.each([
    ['````', '````', true],
    ['  ````` ', '````', true],
    ['\t````', '````', true],
    ['```', '````', false],
    ['~~~~', '````', false],
    ['````ts', '````', false],
    ['    ````', '````', false],
  ])('reads %s against %s as %s', (line, mark, closes) => {
    expect(closesFence(line, mark)).toBe(closes);
  });
});

describe('fencedCode', () => {
  it.each([
    ['a', '```\na\n```'],
    ['', '```\n```'],
    ['``', '```\n``\n```'],
    ['```\na\n```', '````\n```\na\n```\n````'],
    ['a `````` b', '```````\na `````` b\n```````'],
    ['~~~\na\n~~~', '```\n~~~\na\n~~~\n```'],
  ])('writes %j', (code, expected) => {
    expect(fencedCode(code, '')).toBe(expected);
  });

  it('uses tildes for a language that holds a backtick', () => {
    expect(fencedCode('~~~', 'a`b')).toBe('~~~~a`b\n~~~\n~~~~');
  });
});
