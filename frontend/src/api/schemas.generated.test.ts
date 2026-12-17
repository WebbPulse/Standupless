/**
 * The checked in response schemas match what the generator writes from the
 * backend's current OpenAPI document, so a backend model change cannot ship
 * without the schemas it is parsed with.
 */

import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { format, resolveConfig } from 'prettier';
import { describe, expect, it } from 'vitest';
import {
  generateApiSchemas,
  parseDocument,
  type Json,
} from './schemaGenerator';
import { SCHEMA_NARROWINGS } from './schemaNarrowings';

/** The generated module, as checked in. */
const OUTPUT = join(process.cwd(), 'src/api/schemas.generated.ts');

/**
 * Parses the backend's OpenAPI document.
 *
 * @returns The document as JSON.
 */
const readDocument = (): Json =>
  parseDocument(
    readFileSync(join(process.cwd(), '../backend/openapi.json'), 'utf8')
  );

describe('schemas.generated.ts', () => {
  it('is current with backend/openapi.json', async () => {
    const config = await resolveConfig(OUTPUT);
    const expected = await format(
      generateApiSchemas(readDocument(), SCHEMA_NARROWINGS),
      { ...config, parser: 'typescript' }
    );
    expect(
      readFileSync(OUTPUT, 'utf8'),
      'Run npm run generate:api-schemas'
    ).toBe(expected);
  });
});
