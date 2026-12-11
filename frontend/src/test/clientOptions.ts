/**
 * Request options as the API module tests assert them: the response parser
 * every call now carries is dropped, so a test names only the options that
 * shape the request itself.
 */

/**
 * The request options without their `parse`, or undefined when nothing else
 * was passed.
 *
 * @param options - The options the module handed the client.
 * @returns The same options less `parse`.
 */
export const withoutParse = (options: unknown): unknown => {
  if (typeof options !== 'object' || options === null) return options;
  const rest = Object.fromEntries(
    Object.entries(options).filter(([key]) => key !== 'parse')
  );
  return Object.keys(rest).length === 0 ? undefined : rest;
};
