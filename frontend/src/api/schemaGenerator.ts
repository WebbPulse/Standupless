/**
 * Turns the backend's OpenAPI document into zod schemas for every body the API
 * answers with. Only the schemas a successful response reaches are emitted, in
 * dependency order, each named after its component with a `Schema` suffix.
 * Response checks are about shape, so length, pattern and range constraints
 * are left to the server that already enforced them, and an object keeps any
 * property it does not declare rather than dropping it.
 */

import { z } from 'zod';

/** A JSON value, as the OpenAPI document holds it. */
export type Json =
  null | boolean | number | string | Json[] | { [key: string]: Json };

/**
 * Parses an OpenAPI document's text.
 *
 * @param text - The document as JSON text.
 * @returns The parsed document.
 * @throws SyntaxError when the text is not JSON.
 */
export const parseDocument = (text: string): Json =>
  z.json().parse(JSON.parse(text));

/** A JSON object. */
type JsonObject = { [key: string]: Json };

/** Any string that starts with `prefix`, as a member of a narrowed set. */
export interface PrefixedString {
  readonly prefix: string;
}

/** One allowed value of a narrowed property. */
export type NarrowedValue = string | number | PrefixedString;

/** Allowed values for properties, by component name and then property name. */
export type Narrowings = Readonly<
  Record<string, Readonly<Record<string, readonly NarrowedValue[]>>>
>;

/** The extension key a narrowed string member carries its required prefix in. */
const PREFIX_KEY = 'x-prefix';

/** The extension key marking a property its model builds with no arguments. */
const FACTORY_KEY = 'x-factory-default';

/** The prefix every component reference carries. */
const REF_PREFIX = '#/components/schemas/';

/**
 * Whether a JSON value is an object rather than an array or a scalar.
 *
 * @param value - The value to test.
 * @returns True for a plain JSON object.
 */
const isObject = (value: Json | undefined): value is JsonObject =>
  typeof value === 'object' && value !== null && !Array.isArray(value);

/**
 * The object under `key`, or an empty object when there is none.
 *
 * @param value - The object to read.
 * @param key - The member to read.
 * @returns The member when it is an object.
 */
const objectAt = (value: JsonObject, key: string): JsonObject => {
  const member = value[key];
  return isObject(member) ? member : {};
};

/**
 * The component name a `$ref` points at.
 *
 * @param schema - A schema that may be a reference.
 * @returns The component name, or null when the schema is not a reference.
 */
const refName = (schema: JsonObject): string | null => {
  const ref = schema['$ref'];
  return typeof ref === 'string' && ref.startsWith(REF_PREFIX)
    ? ref.slice(REF_PREFIX.length)
    : null;
};

/**
 * Every component name a schema refers to, however deep.
 *
 * @param value - The schema or part of one.
 * @param found - The set the names are added to.
 * @returns The same set.
 */
const collectRefs = (value: Json, found: Set<string>): Set<string> => {
  if (Array.isArray(value)) {
    value.forEach((item) => collectRefs(item, found));
  } else if (isObject(value)) {
    const name = refName(value);
    if (name !== null) {
      found.add(name);
    }
    Object.values(value).forEach((item) => collectRefs(item, found));
  }
  return found;
};

/**
 * The components the success responses of every operation refer to directly.
 *
 * @param paths - The document's `paths`.
 * @returns The referenced component names.
 */
const responseRoots = (paths: JsonObject): Set<string> => {
  const roots = new Set<string>();
  for (const operations of Object.values(paths)) {
    if (!isObject(operations)) {
      continue;
    }
    for (const operation of Object.values(operations)) {
      if (!isObject(operation)) {
        continue;
      }
      const responses = objectAt(operation, 'responses');
      for (const [code, response] of Object.entries(responses)) {
        if (code.startsWith('2')) {
          collectRefs(response, roots);
        }
      }
    }
  }
  return roots;
};

/**
 * The components reachable from `roots`, each after everything it refers to.
 *
 * @param roots - The components to start from.
 * @param components - Every component schema by name.
 * @returns The reachable names in dependency order.
 * @throws Error when a reference names a missing component or forms a cycle.
 */
const dependencyOrder = (
  roots: Iterable<string>,
  components: JsonObject
): string[] => {
  const ordered: string[] = [];
  const state = new Map<string, 'visiting' | 'done'>();
  const visit = (name: string): void => {
    const seen = state.get(name);
    if (seen === 'done') {
      return;
    }
    if (seen === 'visiting') {
      throw new Error(`Schema ${name} refers to itself`);
    }
    const schema = components[name];
    if (schema === undefined) {
      throw new Error(`Schema ${name} is not in the document`);
    }
    state.set(name, 'visiting');
    [...collectRefs(schema, new Set<string>())].sort().forEach(visit);
    state.set(name, 'done');
    ordered.push(name);
  };
  [...roots].sort().forEach(visit);
  return ordered;
};

/**
 * A JSON value written as a JavaScript literal that is safe to embed in
 * generated source: `JSON.stringify` with the characters that could end a
 * script element or a line, or open a comment, escaped.
 *
 * @param value - The value to write.
 * @returns The literal's source.
 */
export const codeLiteral = (value: Json): string =>
  JSON.stringify(value)
    .replace(/</g, '\\u003C')
    .replace(/>/g, '\\u003E')
    .replace(/\//g, '\\u002F')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');

/** What every generated identifier must look like. */
const IDENTIFIER = /^[A-Za-z_$][\w$]*$/;

/**
 * Gives each component a short TypeScript name: the last segment of a module
 * qualified name, and for two components sharing that segment, the one under
 * `app__common__` keeps it while the other is prefixed with its module.
 *
 * @param names - The component names.
 * @returns Each component's exported identifier.
 * @throws Error for a name that does not make a valid identifier.
 */
const identifiers = (names: string[]): Map<string, string> => {
  const byShort = new Map<string, string[]>();
  for (const name of names) {
    const short = name.split('__').at(-1) ?? name;
    byShort.set(short, [...(byShort.get(short) ?? []), name]);
  }
  const result = new Map<string, string>();
  for (const [short, owners] of byShort) {
    for (const name of owners) {
      const segments = name.split('__');
      const module = segments.at(-2) ?? '';
      const keepsShort =
        owners.length === 1 || name.startsWith('app__common__');
      const prefix = keepsShort
        ? ''
        : module.charAt(0).toUpperCase() + module.slice(1);
      const identifier = `${prefix}${short}Schema`;
      if (!IDENTIFIER.test(identifier)) {
        throw new Error(
          `Component ${codeLiteral(name)} does not make an identifier`
        );
      }
      result.set(name, identifier);
    }
  }
  return result;
};

/**
 * A property key as it can be written in an object literal.
 *
 * @param key - The property name.
 * @returns The key, quoted when it is not a plain identifier.
 */
const propertyKey = (key: string): string =>
  IDENTIFIER.test(key) ? key : codeLiteral(key);

/**
 * The zod expression for one JSON schema.
 *
 * @param schema - The schema.
 * @param names - Each component's exported identifier.
 * @returns A zod expression.
 * @throws Error for a reference to a component with no identifier.
 */
const expression = (schema: Json, names: Map<string, string>): string => {
  if (!isObject(schema)) {
    return 'z.unknown()';
  }
  const ref = refName(schema);
  if (ref !== null) {
    const identifier = names.get(ref);
    if (identifier === undefined) {
      throw new Error(`No schema emitted for ${ref}`);
    }
    return identifier;
  }
  const allOf = schema['allOf'];
  if (Array.isArray(allOf) && allOf.length === 1 && allOf[0] !== undefined) {
    return expression(allOf[0], names);
  }
  const anyOf = schema['anyOf'] ?? schema['oneOf'];
  if (Array.isArray(anyOf)) {
    return union(anyOf, names);
  }
  if ('const' in schema && schema['const'] !== undefined) {
    return `z.literal(${codeLiteral(schema['const'])})`;
  }
  const values = schema['enum'];
  if (Array.isArray(values)) {
    return enumeration(values);
  }
  const type = schema['type'];
  if (Array.isArray(type)) {
    return union(
      type.map((member) => ({ ...schema, type: member })),
      names
    );
  }
  return typed(schema, type, names);
};

/**
 * The zod expression for a union, folding a `null` member into `.nullable()`.
 *
 * @param members - The union's member schemas.
 * @param names - Each component's exported identifier.
 * @returns A zod expression.
 */
const union = (members: Json[], names: Map<string, string>): string => {
  const isNull = (member: Json): boolean =>
    isObject(member) && member['type'] === 'null';
  const rest = members.filter((member) => !isNull(member));
  const nullable = rest.length < members.length;
  const [only] = rest;
  const inner =
    rest.length === 1 && only !== undefined
      ? expression(only, names)
      : rest.length === 0
        ? 'z.null()'
        : `z.union([${rest.map((member) => expression(member, names)).join(', ')}])`;
  return nullable && rest.length > 0 ? `${inner}.nullable()` : inner;
};

/**
 * The zod expression for an `enum`.
 *
 * @param values - The allowed values.
 * @returns A zod enum for strings, otherwise a union of literals.
 */
const enumeration = (values: Json[]): string => {
  const strings = values.filter(
    (value): value is string => typeof value === 'string'
  );
  if (strings.length === values.length) {
    return `z.enum([${strings.map((value) => codeLiteral(value)).join(', ')}])`;
  }
  const literals = values.map(
    (value) =>
      `${value === null ? 'z.null()' : `z.literal(${codeLiteral(value)})`}`
  );
  const [only] = literals;
  return literals.length === 1 && only !== undefined
    ? only
    : `z.union([${literals.join(', ')}])`;
};

/**
 * The zod expression for a schema with a single `type`.
 *
 * @param schema - The schema.
 * @param type - Its `type`, if any.
 * @param names - Each component's exported identifier.
 * @returns A zod expression.
 */
const typed = (
  schema: JsonObject,
  type: Json | undefined,
  names: Map<string, string>
): string => {
  switch (type) {
    case 'string':
      return typeof schema[PREFIX_KEY] === 'string'
        ? `z.templateLiteral([${codeLiteral(schema[PREFIX_KEY])}, z.string()])`
        : 'z.string()';
    case 'integer':
    case 'number':
      return 'z.number()';
    case 'boolean':
      return 'z.boolean()';
    case 'null':
      return 'z.null()';
    case 'array':
      return array(schema, names);
    case 'object':
      return object(schema, names);
    default:
      return isObject(schema['properties'])
        ? object(schema, names)
        : 'z.unknown()';
  }
};

/**
 * The zod expression for an array or a tuple.
 *
 * @param schema - The array schema.
 * @param names - Each component's exported identifier.
 * @returns A zod expression.
 */
const array = (schema: JsonObject, names: Map<string, string>): string => {
  const prefix = schema['prefixItems'];
  if (Array.isArray(prefix)) {
    return `z.tuple([${prefix.map((item) => expression(item, names)).join(', ')}])`;
  }
  const items = schema['items'];
  return `z.array(${items === undefined ? 'z.unknown()' : expression(items, names)})`;
};

/**
 * The zod expression for an object: its declared properties, each optional
 * unless required, or a record when it only declares the type of its values.
 *
 * @param schema - The object schema.
 * @param names - Each component's exported identifier.
 * @returns A zod expression.
 */
const object = (schema: JsonObject, names: Map<string, string>): string => {
  const properties = objectAt(schema, 'properties');
  const additional = schema['additionalProperties'];
  const values =
    additional === undefined || typeof additional === 'boolean'
      ? 'z.unknown()'
      : expression(additional, names);
  const keys = Object.keys(properties);
  if (keys.length === 0) {
    return `z.record(z.string(), ${values})`;
  }
  const required = new Set(
    Array.isArray(schema['required'])
      ? schema['required'].filter(
          (key): key is string => typeof key === 'string'
        )
      : []
  );
  const members = keys.map((key) => {
    const property = properties[key] ?? {};
    const value = expression(property, names);
    return `${propertyKey(key)}: ${required.has(key) ? value : optional(value, property)}`;
  });
  return `z.looseObject({ ${members.join(', ')} })`;
};

/**
 * The value the server serializes for a property it was given no value for:
 * the schema's `default`, or, since the exported document leaves `None` and
 * factory defaults out, null for a nullable property, an empty list for an
 * array, an empty object for a record and null for a property of any type.
 *
 * @param property - The property's schema.
 * @returns The default as JSON, or undefined when none can be told.
 */
const implicitDefault = (property: JsonObject): Json | undefined => {
  if ('default' in property) {
    return property['default'];
  }
  const members = property['anyOf'];
  if (
    Array.isArray(members) &&
    members.some((member) => isObject(member) && member['type'] === 'null')
  ) {
    return null;
  }
  if (property['type'] === 'array') {
    return [];
  }
  if (property['type'] === 'object' && !isObject(property['properties'])) {
    return {};
  }
  const typeless = ![
    'type',
    'anyOf',
    'oneOf',
    'allOf',
    '$ref',
    'enum',
    'const',
  ].some((key) => key in property);
  return typeless ? null : undefined;
};

/**
 * A property the schema does not require. The server serializes every field
 * of its response models, filling in the default of one it was given no value
 * for, so such a property parses to that default when absent. One whose
 * default cannot be told, a factory default such as a timestamp, is always
 * present and so required.
 *
 * @param value - The property's zod expression.
 * @param property - The property's schema.
 * @returns The zod expression for the optional property.
 */
const optional = (value: string, property: Json): string => {
  if (isObject(property) && property[FACTORY_KEY] === true) {
    return `${value}.default(() => ${value}.parse({}))`;
  }
  const fallback = isObject(property) ? implicitDefault(property) : undefined;
  if (fallback === undefined) {
    return value;
  }
  const literal = codeLiteral(fallback);
  return typeof fallback === 'object' && fallback !== null
    ? `${value}.default(() => (${literal}))`
    : `${value}.default(${literal})`;
};

/**
 * Whether a schema is a bare string or number, with no set of values of its
 * own yet.
 *
 * @param schema - The schema to test.
 * @returns True when narrowing it can only tighten it.
 */
const isOpenScalar = (schema: JsonObject): boolean =>
  typeof schema['type'] === 'string' &&
  ['string', 'integer', 'number'].includes(schema['type']) &&
  !('enum' in schema) &&
  !('const' in schema);

/**
 * A scalar schema held to the given values: an enum of the literals, joined
 * by a prefixed string for each prefix.
 *
 * @param scalar - The string or number schema.
 * @param values - The allowed values.
 * @returns The narrowed schema.
 */
const narrowScalar = (
  scalar: JsonObject,
  values: readonly NarrowedValue[]
): Json => {
  const rest = Object.fromEntries(
    Object.entries(scalar).filter(
      ([key]) => key !== 'type' && key !== 'pattern'
    )
  );
  const literals = values.filter(
    (value): value is string | number => typeof value !== 'object'
  );
  const prefixed: JsonObject[] = values
    .filter((value): value is PrefixedString => typeof value === 'object')
    .map((value) => ({ type: 'string', [PREFIX_KEY]: value.prefix }));
  const [onlyPrefixed] = prefixed;
  if (literals.length === 0 && prefixed.length === 1 && onlyPrefixed) {
    return { ...rest, ...onlyPrefixed };
  }
  if (prefixed.length === 0) {
    return { ...rest, enum: [...literals] };
  }
  return {
    ...rest,
    anyOf: [
      ...(literals.length > 0 ? [{ enum: [...literals] }] : []),
      ...prefixed,
    ],
  };
};

/**
 * A property schema held to a closed set of values: a string or number
 * becomes an enum of them, keeping the property nullable or a list where it
 * was one. In a union, only the members that do not already name their
 * values are narrowed.
 *
 * @param property - The property's schema.
 * @param values - The allowed values.
 * @returns The narrowed schema.
 * @throws Error when the property is not a string, a number, or a list or
 *   nullable form of one.
 */
const narrow = (property: Json, values: readonly NarrowedValue[]): Json => {
  if (!isObject(property)) {
    throw new Error('Only an object schema can be narrowed');
  }
  const members = property['anyOf'];
  if (Array.isArray(members)) {
    return {
      ...property,
      anyOf: members.map((member) =>
        isObject(member) &&
        (member['type'] === 'null' || 'enum' in member || 'const' in member)
          ? member
          : narrow(member, values)
      ),
    };
  }
  if (property['type'] === 'array' && property['items'] !== undefined) {
    return { ...property, items: narrow(property['items'], values) };
  }
  if (isOpenScalar(property)) {
    return narrowScalar(property, values);
  }
  throw new Error(
    `Cannot narrow a schema of type ${JSON.stringify(property['type'] ?? null)}`
  );
};

/**
 * Applies the narrowings to the component schemas they name.
 *
 * @param components - The component schemas, by qualified name.
 * @param narrowings - Allowed values, by short component name.
 * @returns The component schemas with each narrowed property replaced.
 * @throws Error when a narrowing names no component or property.
 */
const applyNarrowings = (
  components: JsonObject,
  narrowings: Narrowings
): JsonObject => {
  const result: JsonObject = { ...components };
  for (const [component, properties] of Object.entries(narrowings)) {
    const qualified = Object.keys(components).filter(
      (name) => name.split('__').pop() === component
    );
    if (qualified.length === 0) {
      throw new Error(`No component ${component} to narrow`);
    }
    for (const name of qualified) {
      const schema = components[name];
      if (!isObject(schema)) {
        continue;
      }
      const declared = objectAt(schema, 'properties');
      const narrowed: JsonObject = { ...declared };
      for (const [key, values] of Object.entries(properties)) {
        const property = declared[key];
        if (property === undefined) {
          throw new Error(`No property ${component}.${key} to narrow`);
        }
        narrowed[key] = narrow(property, values);
      }
      result[name] = { ...schema, properties: narrowed };
    }
  }
  return result;
};

/**
 * The TSDoc summary for a component: the first paragraph of its description,
 * or a sentence naming it.
 *
 * @param name - The component's identifier.
 * @param schema - The component schema.
 * @returns A single line summary safe inside a block comment.
 */
const summary = (name: string, schema: Json): string => {
  const description =
    isObject(schema) && typeof schema['description'] === 'string'
      ? (schema['description'].split('\n\n')[0] ?? '')
      : '';
  const text = description.replace(/\s+/g, ' ').replace(/\*\//g, '*\\/').trim();
  return text === '' ? `The \`${name}\` response shape.` : text;
};

/**
 * The value a model built with no arguments serializes to, when every one of
 * its properties is optional and has a default that can be told.
 *
 * @param name - The component's name.
 * @param components - The component schemas, by name.
 * @param seen - The components already being resolved, so a cycle ends.
 * @returns The model's empty value, or undefined when it cannot be built.
 */
const emptyModel = (
  name: string,
  components: JsonObject,
  seen: ReadonlySet<string>
): JsonObject | undefined => {
  const schema = components[name];
  if (!isObject(schema) || seen.has(name)) {
    return undefined;
  }
  const properties = objectAt(schema, 'properties');
  const required = schema['required'];
  if (
    Object.keys(properties).length === 0 ||
    (Array.isArray(required) && required.length > 0)
  ) {
    return undefined;
  }
  const value: JsonObject = {};
  for (const [key, property] of Object.entries(properties)) {
    const told = isObject(property) ? implicitDefault(property) : undefined;
    const fallback =
      told === undefined && isObject(property)
        ? referencedDefault(property, components, new Set([...seen, name]))
        : told;
    if (fallback === undefined) {
      return undefined;
    }
    value[key] = fallback;
  }
  return value;
};

/**
 * The default of a property that holds one model, when that model can be
 * built with no arguments. The exported document leaves out the default of a
 * `default_factory` field, and such a field's factory is the model itself.
 *
 * @param property - The property's schema.
 * @param components - The component schemas, by name.
 * @param seen - The components already being resolved.
 * @returns The model's empty value, or undefined.
 */
const referencedDefault = (
  property: JsonObject,
  components: JsonObject,
  seen: ReadonlySet<string> = new Set()
): JsonObject | undefined => {
  const allOf = property['allOf'];
  const [only] = Array.isArray(allOf) ? allOf : [];
  const target =
    Array.isArray(allOf) && allOf.length === 1 && isObject(only)
      ? only
      : property;
  const name = refName(target);
  return name === null ? undefined : emptyModel(name, components, seen);
};

/**
 * Marks every optional property that holds a model which can be built with no
 * arguments, so it parses to that model's empty value when absent.
 *
 * @param components - The component schemas, by name.
 * @returns The component schemas with those properties marked.
 */
const applyFactoryDefaults = (components: JsonObject): JsonObject => {
  const result: JsonObject = {};
  for (const [name, schema] of Object.entries(components)) {
    const declared = isObject(schema) ? objectAt(schema, 'properties') : {};
    if (!isObject(schema) || Object.keys(declared).length === 0) {
      result[name] = schema;
      continue;
    }
    const required = schema['required'];
    const filled: JsonObject = {};
    for (const [key, property] of Object.entries(declared)) {
      const fallback =
        isObject(property) &&
        !(Array.isArray(required) && required.includes(key)) &&
        implicitDefault(property) === undefined
          ? referencedDefault(property, components)
          : undefined;
      filled[key] =
        fallback === undefined || !isObject(property)
          ? property
          : { ...property, [FACTORY_KEY]: true };
    }
    result[name] = { ...schema, properties: filled };
  }
  return result;
};

/**
 * Builds the schema module for an OpenAPI document.
 *
 * @param document - The parsed OpenAPI document.
 * @param narrowings - Properties to hold to a closed set of values.
 * @returns The module's source, before formatting.
 * @throws Error when the document is not an object, a reference dangles or a
 *   narrowing names nothing.
 */
export const generateApiSchemas = (
  document: Json,
  narrowings: Narrowings = {}
): string => {
  if (!isObject(document)) {
    throw new Error('The OpenAPI document is not an object');
  }
  const components = applyFactoryDefaults(
    applyNarrowings(
      objectAt(objectAt(document, 'components'), 'schemas'),
      narrowings
    )
  );
  const ordered = dependencyOrder(
    responseRoots(objectAt(document, 'paths')),
    components
  );
  const names = identifiers(ordered);
  const declarations = ordered.map((name) => {
    const identifier = names.get(name) ?? name;
    const schema = components[name] ?? {};
    return `/** ${summary(identifier.replace(/Schema$/, ''), schema)} */\nexport const ${identifier} = ${expression(schema, names)};`;
  });
  return [
    '/**',
    ' * Runtime schemas for every body the Standupless API answers with, generated',
    ' * from backend/openapi.json by `npm run generate:api-schemas`. Edit the',
    ' * backend models and regenerate rather than editing this file.',
    ' */',
    '',
    "import { z } from 'zod';",
    '',
    ...declarations.flatMap((declaration) => [declaration, '']),
  ].join('\n');
};
