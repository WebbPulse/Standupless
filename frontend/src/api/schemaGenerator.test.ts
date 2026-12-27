/**
 * The OpenAPI to zod schema generator, read through the module it writes.
 */

import { describe, expect, it } from 'vitest';
import { codeLiteral, generateApiSchemas, type Json } from './schemaGenerator';

/**
 * A JSON response body that refers to one component.
 *
 * @param name - The component the body is.
 * @returns The operation's `responses` entry for a 200.
 */
const answers = (name: string): Json => ({
  '200': {
    content: {
      'application/json': {
        schema: { $ref: `#/components/schemas/${name}` },
      },
    },
  },
});

/** A document with one read, one write that answers nothing, and three models. */
const DOCUMENT: Json = {
  paths: {
    '/outer': { get: { responses: answers('Outer') } },
    '/body': {
      post: {
        requestBody: {
          content: {
            'application/json': {
              schema: { $ref: '#/components/schemas/Body' },
            },
          },
        },
        responses: { '204': {} },
      },
    },
  },
  components: {
    schemas: {
      Outer: {
        type: 'object',
        description: 'The outer model.\n\nA second paragraph.',
        required: ['inner', 'kind'],
        properties: {
          inner: { $ref: '#/components/schemas/Inner' },
          kind: { type: 'string' },
          note: { anyOf: [{ type: 'string' }, { type: 'null' }] },
          tags: { type: 'array', items: { type: 'string' } },
          count: { type: 'integer', default: 3 },
        },
      },
      Inner: {
        type: 'object',
        required: ['id'],
        properties: { id: { type: 'string' }, mode: { enum: ['a', 'b'] } },
      },
      Body: { type: 'object', properties: { x: { type: 'string' } } },
    },
  },
};

describe('generateApiSchemas', () => {
  it('emits only the models a response reaches, dependencies first', () => {
    const source = generateApiSchemas(DOCUMENT);
    expect(source).not.toContain('BodySchema');
    expect(source.indexOf('export const InnerSchema')).toBeGreaterThan(-1);
    expect(source.indexOf('export const InnerSchema')).toBeLessThan(
      source.indexOf('export const OuterSchema')
    );
  });

  it('keeps undeclared properties and names each model after its component', () => {
    expect(generateApiSchemas(DOCUMENT)).toContain(
      'export const InnerSchema = z.looseObject({ id: z.string(), mode: z.enum(["a", "b"]) });'
    );
  });

  it('fills the defaults the exported document leaves out', () => {
    const source = generateApiSchemas(DOCUMENT);
    expect(source).toContain('note: z.string().nullable().default(null)');
    expect(source).toContain('tags: z.array(z.string()).default(() => ([]))');
    expect(source).toContain('count: z.number().default(3)');
  });

  it('fills a model property its factory builds empty', () => {
    const source = generateApiSchemas({
      paths: { '/rollup': { get: { responses: answers('Rollup') } } },
      components: {
        schemas: {
          Rollup: {
            type: 'object',
            properties: {
              counts: { $ref: '#/components/schemas/Counts' },
              owner: { $ref: '#/components/schemas/Owner' },
            },
          },
          Counts: {
            type: 'object',
            properties: {
              done: { type: 'integer', default: 0 },
              total: { type: 'integer', default: 0 },
              note: { anyOf: [{ type: 'string' }, { type: 'null' }] },
            },
          },
          Owner: {
            type: 'object',
            required: ['id'],
            properties: { id: { type: 'string' } },
          },
        },
      },
    });
    expect(source).toContain(
      'counts: CountsSchema.default(() => CountsSchema.parse({}))'
    );
    expect(source).toContain('owner: OwnerSchema })');
  });

  it('documents each model with the first paragraph of its description', () => {
    const source = generateApiSchemas(DOCUMENT);
    expect(source).toContain('/** The outer model. */');
    expect(source).toContain('/** The `Inner` response shape. */');
  });

  it('holds a narrowed property to its values and prefixes', () => {
    expect(
      generateApiSchemas(DOCUMENT, { Outer: { kind: ['x', { prefix: 'p:' }] } })
    ).toContain(
      'kind: z.union([z.enum(["x"]), z.templateLiteral(["p:", z.string()])])'
    );
  });

  it('refuses a narrowing that names no component', () => {
    expect(() =>
      generateApiSchemas(DOCUMENT, { Missing: { kind: ['x'] } })
    ).toThrow('No component Missing to narrow');
  });

  it('refuses a reference to a model the document lacks', () => {
    expect(() =>
      generateApiSchemas({
        paths: { '/gone': { get: { responses: answers('Gone') } } },
        components: { schemas: {} },
      })
    ).toThrow('Schema Gone is not in the document');
  });

  it('refuses a document that is not an object', () => {
    expect(() => generateApiSchemas([])).toThrow(
      'The OpenAPI document is not an object'
    );
  });
  it('escapes hostile strings in every literal it writes', () => {
    const hostile = '"); alert(1); //</script>\u2028*/';
    const source = generateApiSchemas({
      paths: { '/evil': { get: { responses: answers('Evil') } } },
      components: {
        schemas: {
          Evil: {
            type: 'object',
            required: ['kind', 'tag'],
            properties: {
              [hostile]: { type: 'string', default: hostile },
              kind: { enum: [hostile] },
              tag: { const: hostile },
            },
          },
        },
      },
    });
    const escaped = codeLiteral(hostile);
    expect(source).toContain(`${escaped}: z.string().default(${escaped})`);
    expect(source).toContain(`kind: z.enum([${escaped}])`);
    expect(source).toContain(`tag: z.literal(${escaped})`);
    expect(source).not.toContain('</script>');
    expect(source).not.toContain('\u2028');
    expect(source).not.toContain('//');
  });

  it('refuses a component name that does not make an identifier', () => {
    expect(() =>
      generateApiSchemas({
        paths: { '/evil': { get: { responses: answers('a;alert(1)') } } },
        components: { schemas: { 'a;alert(1)': { type: 'string' } } },
      })
    ).toThrow('Component "a;alert(1)" does not make an identifier');
  });
});

describe('codeLiteral', () => {
  it('writes a literal that reads back as the same value', () => {
    const value: Json = { a: ['</script>', '\u2028\u2029', 'x/y', 1, null] };
    const literal = codeLiteral(value);
    expect(literal).not.toMatch(/[<>/\u2028\u2029]/);
    expect(JSON.parse(literal)).toEqual(value);
  });
});
