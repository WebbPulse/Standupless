/**
 * Conditional reads for polled queries. A read handed the context
 * `usePolledQuery` gives its fetcher sends the held ETag as `If-None-Match`
 * and answers a `PolledResponse`, so the shared query cache keeps the tag and
 * a quiet poll is a bodiless 304. Handed a bare signal, the same read answers
 * the shaped body as it always has, so every other caller is unchanged.
 */

import {
  polledResponse,
  type PolledQueryContext,
  type PolledResponse,
} from '@webbpulse/api-client/react';
import type { ResponseParser } from '@webbpulse/api-client';
import apiClient, { type RequestOptions } from './client';

/**
 * What a read accepts in place of a bare signal: nothing, the caller's signal,
 * or the context `usePolledQuery` hands its fetcher.
 */
export type ReadContext = AbortSignal | PolledQueryContext | undefined;

/** Whether a read was handed a polled query's context rather than a signal. */
export const isPolledContext = (
  context: ReadContext
): context is PolledQueryContext =>
  context !== undefined && !(context instanceof AbortSignal);

/**
 * One GET whose body `parse` checks and `read` shapes into what the caller
 * holds. `options` builds the request options from the signal, the way the
 * read always has. `read` never sees the empty body of a 304, which answers
 * no shaped value. Given a polled query's context, the context's conditional
 * headers are merged in and the answer is a `PolledResponse`.
 *
 * @param path - The route to read.
 * @param parse - The parser the response body must pass.
 * @param options - Builds the request options from the caller's signal.
 * @param context - The caller's signal or the polled query's context.
 * @param read - Shapes the parsed body into the value the caller holds.
 * @returns The shaped value, or a `PolledResponse` carrying it.
 * @throws ApiResponseValidationError when the body does not fit `parse`.
 */
export async function conditionalGet<Body, T>(
  path: string,
  parse: ResponseParser<Body>,
  options: (signal: AbortSignal | undefined) => RequestOptions | undefined,
  context: ReadContext,
  read: (body: Body) => T
): Promise<T | PolledResponse<T | undefined>> {
  if (!isPolledContext(context)) {
    const response = await apiClient.get<Body>(path, {
      ...options(context),
      parse,
    });
    return read(response.data);
  }
  const base = options(context.signal);
  const response = await apiClient.get<Body>(path, {
    ...base,
    headers: { ...base?.headers, ...context.headers },
    parse,
  });
  return polledResponse<T | undefined>({
    status: response.status,
    headers: response.headers,
    data: response.status === 304 ? undefined : read(response.data),
  });
}
