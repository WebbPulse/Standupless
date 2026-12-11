/**
 * Writes `src/api/schemas.generated.ts` from `backend/openapi.json`: the zod
 * schemas every API response is parsed with. Run it after the backend's
 * OpenAPI document changes; `src/api/schemas.generated.test.ts` fails while
 * the checked in module is behind the document.
 */

import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { format, resolveConfig } from 'prettier';
import {
  generateApiSchemas,
  parseDocument,
} from './src/api/schemaGenerator.ts';
import { SCHEMA_NARROWINGS } from './src/api/schemaNarrowings.ts';

/** The backend's exported OpenAPI document. */
const OPENAPI = resolve(import.meta.dirname, '../backend/openapi.json');

/** The generated schema module. */
const OUTPUT = resolve(import.meta.dirname, 'src/api/schemas.generated.ts');

/**
 * Reads the document, generates the module, formats it with the repository's
 * Prettier configuration and writes it.
 *
 * @returns Nothing once the module is written.
 */
const main = async (): Promise<void> => {
  const document = parseDocument(await readFile(OPENAPI, 'utf8'));
  const config = await resolveConfig(OUTPUT);
  const source = await format(generateApiSchemas(document, SCHEMA_NARROWINGS), {
    ...config,
    parser: 'typescript',
  });
  await writeFile(OUTPUT, source);
};

await main();
