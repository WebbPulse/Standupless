/**
 * The OpenAPI to zod schema generator, read through the module it writes.
 */

import { describe, expect, it } from 'vitest';
import { generateApiSchemas, type Json } from './schemaGenerator';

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
});
