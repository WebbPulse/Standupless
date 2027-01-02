/**
 * Keeps the time the editor spends reading Markdown in step with the text's
 * length. Each block type is asked about every block and handed all the text
 * that follows, so a long text of short blocks was read over and over. Here a
 * block type sees the following text only when its opening line could begin
 * that block, and the paragraph search stops at the blank line that ends the
 * paragraph. What is still read more than once is counted, and a text that
 * costs too much is given up on, so it can be shown as its source instead.
 */

import {
  Tokenizer,
  type Marked,
  type MarkedExtension,
  type TokenizerAndRendererExtension,
} from 'marked';
import { escapeCodePipes } from './plainTable';

/** How much weighted reading ahead one parse may do before giving up. */
export const PARSE_BUDGET = 800_000_000;

/**
 * What reading one character costs, by who reads it, relative to a plain
 * search along a line. Measured, as some readers go over each one many times.
 * A code block is counted once, for the controls drawn on it.
 */
const WEIGHTS = {
  inline: 1,
  paragraph: 3,
  block: 10,
  emphasis: 80,
  codeBlock: 400_000,
} as const;

/** Thrown out of a parse that has spent its budget. */
export class ParseBudgetError extends Error {
  /** Creates the error. */
  constructor() {
    super('The Markdown costs too much to parse');
    this.name = 'ParseBudgetError';
  }
}

/** What a block can open with, by the name its tokenizer registers under. */
const OPENINGS: Readonly<Record<string, RegExp>> = {
  orderedList: /^\s*[a-z\d]+[.)]/i,
  taskList: /^\s*[-+*]\s+\[/,
  callout: /^ {0,3}>/,
  collapsibleSection: /^\s*<details/i,
  blockMath: /^\s*\$\$/,
};

/** The blank line or heading that ends a paragraph, whatever follows it. */
const PARAGRAPH_END = /\n(?: *\n| {0,3}#{1,6}[ \t])/;

/** The text up to the end of the paragraph it starts in. */
const ownParagraph = (src: string): string => {
  const end = PARAGRAPH_END.exec(src);
  return end === null ? src : src.slice(0, end.index + 1);
};

/** A table's rule line under a header line, as far as it takes to tell. */
const TABLE_OPENING = /^[^\n]*\n(?=[^\n]*[|:])[ \t|:]*-[ \t|:-]*(?:\n|$)/;

/** A letter or digit, after which an underscore never opens an emphasis. */
const WORD_END = /[\p{L}\p{N}]$/u;

/** Counts what a parse reads ahead, and ends one that reads too much. */
export class ParseBudget {
  private left: number | null = null;

  /**
   * Runs a parse against a fresh budget. A parse inside another shares the
   * outer one's.
   *
   * @param parse - The parse to run.
   * @returns What the parse returned, or null when it ran out of budget.
   */
  run<Result>(parse: () => Result): Result | null {
    if (this.left !== null) return parse();
    this.left = PARSE_BUDGET;
    try {
      return parse();
    } catch (error) {
      if (error instanceof ParseBudgetError) return null;
      throw error;
    } finally {
      this.left = null;
    }
  }

  /**
   * Counts characters read, doing nothing outside {@link ParseBudget.run}.
   *
   * @param characters - How many characters are about to be read.
   * @param reader - Who reads them, which sets what each one costs.
   * @throws ParseBudgetError when the running parse has none left.
   */
  spend(characters: number, reader: keyof typeof WEIGHTS): void {
    if (this.left === null) return;
    this.left -= characters * WEIGHTS[reader];
    if (this.left < 0) throw new ParseBudgetError();
  }
}

/** An extension that reads ahead only where it could match, and is counted. */
const bounded = (
  extension: TokenizerAndRendererExtension,
  budget: ParseBudget
): TokenizerAndRendererExtension => {
  if (!('tokenizer' in extension)) return extension;
  const { level, name, start, tokenizer } = extension;
  const opening = level === 'block' ? OPENINGS[name] : undefined;
  return {
    ...extension,
    ...(start === undefined
      ? {}
      : {
          start(src) {
            const seen = level === 'block' ? ownParagraph(src) : src;
            budget.spend(
              seen.length,
              level === 'block' ? 'paragraph' : 'inline'
            );
            return start.call(this, seen);
          },
        }),
    tokenizer(src, tokens) {
      if (opening !== undefined) {
        if (!opening.test(src)) return undefined;
        budget.spend(src.length, 'block');
      }
      return tokenizer.call(this, src, tokens);
    },
  };
};

/**
 * Bounds every extension registered with a marked instance from now on, and
 * counts what its own readers go over more than once. Tables are read with the
 * pipes in their code spans escaped, in one pass.
 *
 * @param instance - The instance to bound, before anything registers with it.
 * @returns The budget its parses are counted against.
 */
export const boundReading = (instance: Marked): ParseBudget => {
  const budget = new ParseBudget();
  const register = instance.use.bind(instance);
  const builtIn = new Tokenizer(instance.defaults);
  register({
    tokenizer: {
      emStrong(src, maskedSrc, prevChar) {
        const token = builtIn.emStrong.call(this, src, maskedSrc, prevChar);
        const searched =
          token === undefined &&
          (src.startsWith('*') ||
            (src.startsWith('_') && !WORD_END.test(prevChar ?? '')));
        if (searched) budget.spend(src.length, 'emphasis');
        return token;
      },
      fences(src) {
        const token = builtIn.fences.call(this, src);
        if (token !== undefined) budget.spend(1, 'codeBlock');
        return token;
      },
      code(src) {
        const token = builtIn.code.call(this, src);
        if (token !== undefined) budget.spend(1, 'codeBlock');
        return token;
      },
      table(src) {
        if (!TABLE_OPENING.test(src)) return undefined;
        const own = this.rules.block.table.exec(src)?.[0];
        if (own === undefined) return undefined;
        budget.spend(own.length, 'block');
        const rows = own.split('\n');
        if (rows[1]?.includes('|') !== true) return false;
        const escaped = rows.map(escapeCodePipes).join('\n');
        if (escaped === own) return false;
        const token = builtIn.table.call(this, escaped);
        if (token === undefined) return undefined;
        const lines = token.raw.split('\n').length;
        const raw = src.split('\n', lines).join('\n');
        return { ...token, raw };
      },
    },
  });
  const registerBounded = (...packs: MarkedExtension[]) =>
    register(
      ...packs.map((pack) =>
        pack.extensions == null
          ? pack
          : {
              ...pack,
              extensions: pack.extensions.map((extension) =>
                bounded(extension, budget)
              ),
            }
      )
    );
  Object.assign(instance, { use: registerBounded });
  return budget;
};
