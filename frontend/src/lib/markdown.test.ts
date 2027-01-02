import { describe, expect, it } from 'vitest';
import {
  isSafeUrl,
  parseInline,
  parseMarkdown,
  readSummary,
  writeSummary,
} from './markdown';

describe('parseInline', () => {
  it('reads emphasis, code and strikethrough', () => {
    expect(parseInline('a **bold** and *soft* `x` ~~gone~~')).toEqual([
      { type: 'text', value: 'a ' },
      { type: 'strong', children: [{ type: 'text', value: 'bold' }] },
      { type: 'text', value: ' and ' },
      { type: 'em', children: [{ type: 'text', value: 'soft' }] },
      { type: 'text', value: ' ' },
      { type: 'code', value: 'x' },
      { type: 'text', value: ' ' },
      { type: 'del', children: [{ type: 'text', value: 'gone' }] },
    ]);
  });

  it('keeps Markdown inside a code span as text', () => {
    expect(parseInline('`**not bold**`')).toEqual([
      { type: 'code', value: '**not bold**' },
    ]);
  });

  it('links http, https and mailto targets', () => {
    expect(parseInline('[docs](https://example.com/a)')).toEqual([
      {
        type: 'link',
        href: 'https://example.com/a',
        children: [{ type: 'text', value: 'docs' }],
      },
    ]);
  });

  it('embeds an image by its stored content path', () => {
    const src = '/api/workspaces/ws-1/attachments/att-1/content?issue_id=iss-1';
    expect(parseInline(`![shot.png](${src})`)).toEqual([
      { type: 'image', src, alt: 'shot.png' },
    ]);
  });

  it('embeds a video when the content path carries the marker', () => {
    const src =
      '/api/workspaces/ws-1/attachments/att-2/content?issue_id=iss-1&media=video';
    expect(parseInline(`![demo.mp4](${src})`)).toEqual([
      { type: 'video', src, alt: 'demo.mp4' },
    ]);
  });

  it('embeds an https image and leaves any other target as text', () => {
    expect(parseInline('![a](https://example.com/a.png)')).toEqual([
      { type: 'image', src: 'https://example.com/a.png', alt: 'a' },
    ]);
    expect(parseInline('![a](javascript:alert)')).toEqual([
      { type: 'text', value: '![a](javascript:alert)' },
    ]);
    expect(parseInline('![a](http://example.com/a.png)')).toEqual([
      { type: 'text', value: '![a](http://example.com/a.png)' },
    ]);
  });

  it('links a file by its stored content path', () => {
    const href =
      '/api/workspaces/ws-1/attachments/att-3/content?issue_id=iss-1';
    expect(parseInline(`[trace.pdf](${href})`)).toEqual([
      { type: 'link', href, children: [{ type: 'text', value: 'trace.pdf' }] },
    ]);
  });

  it('refuses a javascript target and leaves the text as written', () => {
    expect(parseInline('[x](javascript:alert(1))')).toEqual([
      { type: 'text', value: '[x](javascript:alert(1))' },
    ]);
  });

  it('turns a bare URL into a link without its trailing punctuation', () => {
    expect(parseInline('see https://example.com/x.')).toEqual([
      { type: 'text', value: 'see ' },
      {
        type: 'link',
        href: 'https://example.com/x',
        children: [{ type: 'text', value: 'https://example.com/x' }],
      },
      { type: 'text', value: '.' },
    ]);
  });

  it('reads a stored date chip and leaves an impossible day as text', () => {
    expect(parseInline('due <2026-10-01>.')).toEqual([
      { type: 'text', value: 'due ' },
      { type: 'date', value: '2026-10-01' },
      { type: 'text', value: '.' },
    ]);
    expect(parseInline('due <2026-02-30>')).toEqual([
      { type: 'text', value: 'due <2026-02-30>' },
    ]);
  });

  it('reads a mention but not an email address', () => {
    expect(parseInline('ping @tyler, mail a@b.com')).toEqual([
      { type: 'text', value: 'ping ' },
      { type: 'mention', handle: 'tyler' },
      { type: 'text', value: ', mail a@b.com' },
    ]);
  });

  it('reads an issue key but not one inside a word, path or code', () => {
    expect(
      parseInline('see ENG-12, not xENG-1 or /i/ENG-3 or `ENG-4`')
    ).toEqual([
      { type: 'text', value: 'see ' },
      { type: 'issue', key: 'ENG-12' },
      { type: 'text', value: ', not xENG-1 or /i/ENG-3 or ' },
      { type: 'code', value: 'ENG-4' },
    ]);
  });

  it('keeps a single newline as a break', () => {
    expect(parseInline('one\ntwo')).toEqual([
      { type: 'text', value: 'one' },
      { type: 'break' },
      { type: 'text', value: 'two' },
    ]);
  });

  it('reads a backslash escape as the literal character', () => {
    expect(parseInline('literal \\*not em\\* and a\\_b')).toEqual([
      { type: 'text', value: 'literal *not em* and a_b' },
    ]);
  });
});

describe('parseMarkdown', () => {
  it('splits paragraphs on blank lines', () => {
    expect(parseMarkdown('one\n\ntwo').map((block) => block.type)).toEqual([
      'paragraph',
      'paragraph',
    ]);
  });

  it('reads headings, rules, quotes and fenced code', () => {
    const blocks = parseMarkdown(
      '# Title\n---\n> quoted\n```ts\nconst a = 1;\n```'
    );
    expect(blocks).toEqual([
      {
        type: 'heading',
        level: 1,
        children: [{ type: 'text', value: 'Title' }],
      },
      { type: 'rule' },
      {
        type: 'quote',
        children: [
          { type: 'paragraph', children: [{ type: 'text', value: 'quoted' }] },
        ],
      },
      { type: 'code', language: 'ts', value: 'const a = 1;' },
    ]);
  });

  it('keeps what follows the first paragraph of an item as its blocks', () => {
    expect(parseMarkdown('- one\n\n  more\n  1. inner\n- two')).toEqual([
      {
        type: 'list',
        ordered: false,
        start: 1,
        items: [
          {
            children: [{ type: 'text', value: 'one' }],
            checked: null,
            blocks: [
              {
                type: 'paragraph',
                children: [{ type: 'text', value: 'more' }],
              },
              {
                type: 'list',
                ordered: true,
                start: 1,
                items: [
                  {
                    children: [{ type: 'text', value: 'inner' }],
                    checked: null,
                  },
                ],
              },
            ],
          },
          { children: [{ type: 'text', value: 'two' }], checked: null },
        ],
      },
    ]);
  });

  it('reads a table, fitting each row to its header', () => {
    expect(
      parseMarkdown('| a | b |\n| :-: | --- |\n| 1 |\n| 2 | 3 | 4 |')
    ).toEqual([
      {
        type: 'table',
        alignments: ['center', null],
        header: [
          [{ type: 'text', value: 'a' }],
          [{ type: 'text', value: 'b' }],
        ],
        rows: [
          [[{ type: 'text', value: '1' }], []],
          [[{ type: 'text', value: '2' }], [{ type: 'text', value: '3' }]],
        ],
      },
    ]);
  });

  it('leaves piped text without a matching rule as a paragraph', () => {
    for (const source of ['a | b', 'a | b\n---', 'a | b\n| - | - | - |']) {
      expect(parseMarkdown(source)[0]?.type).toBe('paragraph');
    }
  });

  it('reads bullet, ordered and task lists', () => {
    const [bullets, ordered, tasks] = parseMarkdown(
      '- a\n- b\n\n3. c\n4. d\n\n- [x] done\n- [ ] open'
    );
    expect(bullets).toMatchObject({ type: 'list', ordered: false });
    expect(ordered).toMatchObject({ type: 'list', ordered: true, start: 3 });
    expect(tasks).toMatchObject({
      type: 'list',
      items: [{ checked: true }, { checked: false }],
    });
  });

  it('reads a line of only &nbsp; as a blank line', () => {
    expect(parseMarkdown('one\n\n&nbsp;\n\n &nbsp;&nbsp; \n\ntwo')).toEqual([
      { type: 'paragraph', children: [{ type: 'text', value: 'one' }] },
      { type: 'paragraph', children: [{ type: 'text', value: 'two' }] },
    ]);
  });

  it('reads &nbsp; inside text as a non-breaking space', () => {
    expect(parseMarkdown('a&nbsp;b')).toEqual([
      { type: 'paragraph', children: [{ type: 'text', value: 'a\u00a0b' }] },
    ]);
  });

  it('keeps &nbsp; in code as written', () => {
    expect(parseMarkdown('```\n&nbsp;\n```\n\n`&nbsp;`')).toEqual([
      { type: 'code', language: '', value: '&nbsp;' },
      { type: 'paragraph', children: [{ type: 'code', value: '&nbsp;' }] },
    ]);
  });

  it('reads a fence with more than a plain language after it', () => {
    expect(parseMarkdown('```ts title="x"\na\n```\n```c#\nb\n```')).toEqual([
      { type: 'code', language: 'ts', value: 'a' },
      { type: 'code', language: 'c#', value: 'b' },
    ]);
  });

  it('closes a fence only at one as long', () => {
    expect(parseMarkdown('````md\n```\nx\n```\n````\n\ny')).toEqual([
      { type: 'code', language: 'md', value: '```\nx\n```' },
      { type: 'paragraph', children: [{ type: 'text', value: 'y' }] },
    ]);
  });

  it('closes a fence indented by a tab', () => {
    expect(parseMarkdown('\t```\nx\n\t```\n\ny')).toEqual([
      { type: 'code', language: '', value: 'x' },
      { type: 'paragraph', children: [{ type: 'text', value: 'y' }] },
    ]);
  });

  it('leaves an unclosed fence running to the end', () => {
    expect(parseMarkdown('```\nopen')).toEqual([
      { type: 'code', language: '', value: 'open' },
    ]);
  });
});

describe('isSafeUrl', () => {
  it('accepts web and mail links only', () => {
    expect(isSafeUrl('https://a.b')).toBe(true);
    expect(isSafeUrl('mailto:a@b.c')).toBe(true);
    expect(isSafeUrl('javascript:alert(1)')).toBe(false);
    expect(isSafeUrl('data:text/html,x')).toBe(false);
  });
});

describe('collapsible sections', () => {
  it('reads a details block with its summary and body', () => {
    expect(
      parseMarkdown(
        '<details>\n<summary>Logs</summary>\n\nbody\n\n</details>\n\nafter'
      )
    ).toEqual([
      {
        type: 'details',
        summary: 'Logs',
        children: [
          { type: 'paragraph', children: [{ type: 'text', value: 'body' }] },
        ],
      },
      { type: 'paragraph', children: [{ type: 'text', value: 'after' }] },
    ]);
  });

  it('reads the GitHub one line form and drops tags from the summary', () => {
    expect(
      parseMarkdown(
        '<details open><summary><b>Logs</b></summary>\nbody\n</details>'
      )
    ).toEqual([
      {
        type: 'details',
        summary: 'Logs',
        children: [
          { type: 'paragraph', children: [{ type: 'text', value: 'body' }] },
        ],
      },
    ]);
  });

  it('nests sections and skips a closing tag inside fenced code', () => {
    const [outer] = parseMarkdown(
      [
        '<details>',
        '<summary>Outer</summary>',
        '',
        '<details>',
        '<summary>Inner</summary>',
        '',
        '```',
        '</details>',
        '```',
        '',
        '</details>',
        '',
        '</details>',
      ].join('\n')
    );
    expect(outer).toEqual({
      type: 'details',
      summary: 'Outer',
      children: [
        {
          type: 'details',
          summary: 'Inner',
          children: [{ type: 'code', language: '', value: '</details>' }],
        },
      ],
    });
  });

  it('breaks a paragraph at a section and reads one without a summary', () => {
    expect(parseMarkdown('intro\n<details>\nbody\n</details>')).toEqual([
      { type: 'paragraph', children: [{ type: 'text', value: 'intro' }] },
      {
        type: 'details',
        summary: '',
        children: [
          { type: 'paragraph', children: [{ type: 'text', value: 'body' }] },
        ],
      },
    ]);
  });

  it('leaves a section that never closes as text', () => {
    const blocks = parseMarkdown('<details>\n<summary>Logs</summary>\n\nbody');
    expect(blocks.map((block) => block.type)).toEqual([
      'paragraph',
      'paragraph',
    ]);
  });

  it.each([
    ['<b>Logs</b> today', 'Logs today'],
    ['<<b>Logs</b>', 'Logs'],
    ['<scr<b>ipt>Logs', 'ipt>Logs'],
    ['a > b <i>c</i> < d', 'a > b c < d'],
  ])('drops the tags of the summary %s', (raw, text) => {
    expect(readSummary(raw)).toBe(text);
  });

  it('escapes a summary only where it would read as markup', () => {
    expect(writeSummary('a <b> &lt; c & d')).toBe('a &lt;b&gt; &amp;lt; c & d');
    expect(readSummary('a &lt;b&gt; &amp;lt; c & d')).toBe('a <b> &lt; c & d');
    expect(writeSummary('  two\n lines ')).toBe('two lines');
  });
});

describe('callouts', () => {
  const text = (value: string) => ({
    type: 'paragraph',
    children: [{ type: 'text', value }],
  });

  it.each([
    ['NOTE', 'note'],
    ['TIP', 'tip'],
    ['IMPORTANT', 'important'],
    ['WARNING', 'warning'],
    ['CAUTION', 'danger'],
  ])('reads a [!%s] alert as a %s callout', (marker, kind) => {
    expect(parseMarkdown(`> [!${marker}]\n> body`)).toEqual([
      { type: 'callout', kind, children: [text('body')] },
    ]);
  });

  it('reads a lowercase marker and text on the marker line', () => {
    expect(parseMarkdown('> [!tip] Use the CLI\n> today')).toEqual([
      {
        type: 'callout',
        kind: 'tip',
        children: [
          {
            type: 'paragraph',
            children: [
              { type: 'text', value: 'Use the CLI' },
              { type: 'break' },
              { type: 'text', value: 'today' },
            ],
          },
        ],
      },
    ]);
  });

  it('holds several blocks and stops at the first unquoted line', () => {
    expect(parseMarkdown('> [!WARNING]\n> first\n>\n> - one\n\nafter')).toEqual(
      [
        {
          type: 'callout',
          kind: 'warning',
          children: [
            text('first'),
            {
              type: 'list',
              ordered: false,
              start: 1,
              items: [
                { checked: null, children: [{ type: 'text', value: 'one' }] },
              ],
            },
          ],
        },
        text('after'),
      ]
    );
  });

  it('reads an empty alert as an empty callout', () => {
    expect(parseMarkdown('> [!NOTE]')).toEqual([
      { type: 'callout', kind: 'note', children: [] },
    ]);
  });

  it('leaves a quote without a marker, or with an unknown one, a quote', () => {
    expect(parseMarkdown('> plain')).toEqual([
      { type: 'quote', children: [text('plain')] },
    ]);
    expect(parseMarkdown('> [!OTHER]')[0]?.type).toBe('quote');
    expect(parseMarkdown('> body\n> [!NOTE]')[0]?.type).toBe('quote');
  });
});

describe('equations', () => {
  it('reads an inline equation and leaves prices as text', () => {
    expect(parseInline('Energy $E = mc^2$ costs $5 and $10')).toEqual([
      { type: 'text', value: 'Energy ' },
      { type: 'math', latex: 'E = mc^2' },
      { type: 'text', value: ' costs $5 and $10' },
    ]);
  });

  it('keeps an escaped dollar and code as text', () => {
    expect(parseInline('Literal \\$x$ and `$y$`')).toEqual([
      { type: 'text', value: 'Literal $x$ and ' },
      { type: 'code', value: '$y$' },
    ]);
  });

  it('reads a fenced block and a one line block as block equations', () => {
    expect(parseMarkdown('$$\n\\frac{a}{b}\n$$\n\n$$ x^2 $$')).toEqual([
      { type: 'math', latex: '\\frac{a}{b}' },
      { type: 'math', latex: 'x^2' },
    ]);
  });

  it('ends a paragraph at a block equation', () => {
    expect(parseMarkdown('Area\n$$\n\\pi r^2\n$$')).toEqual([
      { type: 'paragraph', children: [{ type: 'text', value: 'Area' }] },
      { type: 'math', latex: '\\pi r^2' },
    ]);
  });

  it('leaves a fence that never closes as text', () => {
    expect(parseMarkdown('$$\nx')[0]?.type).toBe('paragraph');
  });
});

describe('hostile input', () => {
  /** How long a source takes to parse, in milliseconds. */
  const parseTime = (source: string): number => {
    const start = performance.now();
    parseMarkdown(source);
    return performance.now() - start;
  };

  it.each([
    ['a table rule', `a|b\n-${' '.repeat(60_000)}x`],
    ['a list marker', `- ${' '.repeat(60_000)}a\u2028b`],
    [
      'a wide table of short rows',
      `${'a|'.repeat(10_000)}a\n${'-|'.repeat(10_000)}-\n${'x\n'.repeat(10_000)}`,
    ],
    ['a heading with a gap', `# a${' '.repeat(60_000)}x`],
    ['a heading of hashes', `# ${'#'.repeat(60_000)}x`],
    ['a fence with a gap', `\`\`\`${' '.repeat(60_000)}!`],
    ['a bullet under text', `p\n- ${' '.repeat(60_000)}a\u2028b`],
    ['a number under text', `p\n1. ${' '.repeat(60_000)}a\u2028b`],
    ['a task', `- [ ] ${' '.repeat(60_000)}a\u2028b`],
    ['a section opener with a gap', `<details>${' '.repeat(60_000)}a\u2028b`],
    ['sections that never close', '<details>\n'.repeat(12_000)],
    [
      'a summary of open brackets',
      `<details>\n<summary>${'<'.repeat(60_000)}</summary>\n</details>`,
    ],
    ['a one line equation that never closes', `$$${'a'.repeat(60_000)}`],
    ['an equation with a gap', `$$\na${'\n'.repeat(60_000)}b\n$$`],
    ['open brackets', '['.repeat(60_000)],
    ['open images', '!['.repeat(30_000)],
    ['links that never close', '[a]('.repeat(15_000)],
    ['a long run of backticks', '`'.repeat(60_000)],
    [
      'backtick runs of every length',
      Array.from({ length: 340 }, (_, size) => `${'`'.repeat(size)}a`).join(''),
    ],
    ['underscores that never close', '_a '.repeat(30_000)],
    ['deep quotes', '>'.repeat(60_000)],
    [
      'deep sections',
      `${'<details>\n'.repeat(6_000)}${'</details>\n'.repeat(6_000)}`,
    ],
  ])('parses %s the size of a full description quickly', (_, source) => {
    expect(parseTime(source)).toBeLessThan(1_000);
  });

  it.each<[string, (table: string[]) => string[]]>([
    ['one after another', (table) => table],
    ['in quotes', (table) => table.map((line) => `> ${line}`)],
    [
      'in list items',
      (table) => ['- item', '', ...table.map((line) => `  ${line}`)],
    ],
    ['in sections', (table) => ['<details>', '', ...table, '</details>']],
    ['in callouts', (table) => ['[!NOTE]', ...table].map((l) => `> ${l}`)],
  ])('shares one allowance between many wide tables %s', (_, held) => {
    const copies = 40;
    const table = held([
      `${'a|'.repeat(150)}a`,
      `${'-|'.repeat(150)}-`,
      ...Array.from({ length: 66 }, () => 'x|'),
    ]).join('\n');
    const parsed = JSON.stringify(
      parseMarkdown(Array.from({ length: copies }, () => table).join('\n\n'))
    );

    expect(parsed.split('"type":"table"')).toHaveLength(copies + 1);
    const cells = parsed.split(/\[\]|"value":/).length - 1;
    expect(cells).toBeGreaterThan(10_000);
    expect(cells).toBeLessThan(10_000 + copies * (151 + 66 * 2));
  });

  it('spends none of the allowance on a paragraph above a table', () => {
    const wide = [`${'a|'.repeat(150)}a`, `${'-|'.repeat(150)}-`];
    const blocks = parseMarkdown(
      ['text', ...wide, ...Array.from({ length: 66 }, () => 'x|')].join('\n')
    );
    const table = blocks[1];
    if (table?.type !== 'table') throw new Error('expected a table');
    expect(table.rows.every((row) => row.length === 151)).toBe(true);
  });

  it('keeps the text of quotes nested past the limit', () => {
    const quoted = JSON.stringify(parseMarkdown(`${'>'.repeat(5_000)}deep`));
    expect(quoted.split('"type":"quote"')).toHaveLength(102);
    expect(quoted).toContain('deep');
  });

  it('opens a code span only at the start of a run of backticks', () => {
    expect(parseInline('a ```b``')).toEqual([
      { type: 'text', value: 'a ```b``' },
    ]);
    expect(parseInline('``a`b``')).toEqual([{ type: 'code', value: 'a`b' }]);
  });

  it('drops the hashes that close a heading and keeps the rest', () => {
    expect(parseMarkdown('# a # b ##  ')).toEqual([
      {
        type: 'heading',
        level: 1,
        children: [{ type: 'text', value: 'a # b' }],
      },
    ]);
  });

  it('keeps every cell written in a table too large to fill', () => {
    const columns = 200;
    const [table] = parseMarkdown(
      `${'a|'.repeat(columns)}a\n${'-|'.repeat(columns)}-\n${'x|y\n'.repeat(200)}`
    );
    if (table?.type !== 'table') throw new Error('expected a table');
    expect(table.rows).toHaveLength(200);
    expect(table.rows[0]).toHaveLength(columns + 1);
    expect(table.rows[199]).toEqual([
      [{ type: 'text', value: 'x' }],
      [{ type: 'text', value: 'y' }],
    ]);
  });
});
