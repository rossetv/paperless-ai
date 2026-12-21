/**
 * Base URL, error types and the shared request wrapper behind every endpoint.
 *
 * A 401 throws `Unauthenticated` (the app routes to login); any other non-2xx
 * throws `ApiError`; a 2xx resolves to the parsed JSON body.
 */

/** The base URL for all API calls. Same-origin in production; proxied in dev. */
export const BASE_URL: string = import.meta.env.VITE_API_BASE_URL ?? '';

/**
 * Thrown when the server returns a 401 Unauthorised response.
 *
 * The app detects `instanceof Unauthenticated` to redirect to the login screen.
 * This is deliberately NOT a subclass of `ApiError` so the two cases are
 * structurally distinct at the catch site.
 */
export class Unauthenticated extends Error {
  readonly status = 401 as const;
  /** The server's machine code for why (`error` in a JSON body), when it sent one. */
  readonly code: string | undefined;

  constructor(message = 'Unauthenticated — please log in', code?: string) {
    super(message);
    this.code = code;
    this.name = 'Unauthenticated';
    // Restore the prototype chain (required when transpiling to ES5).
    Object.setPrototypeOf(this, new.target.prototype);
  }
}

/**
 * Thrown when the server returns a non-2xx, non-401 response.
 *
 * Carries the HTTP status code for the caller to inspect. When the body held a
 * FastAPI `detail`, `detail` and `message` are that text; otherwise `detail`
 * is undefined and `message` is the generic one. `reason` is the body's
 * machine code for why an AI call failed, as a search's 502 gives it.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string | undefined;
  readonly reason: string | undefined;

  constructor(status: number, message?: string, detail?: string, reason?: string) {
    super(detail ?? message ?? `API error ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.reason = reason;
    Object.setPrototypeOf(this, new.target.prototype);
  }
}

/** The `ApiError` for a failed response, with its body's `detail` and `reason`. */
export async function apiErrorOf(response: Response): Promise<ApiError> {
  let body: unknown;
  try {
    body = JSON.parse(await response.text());
  } catch {
    return new ApiError(response.status);
  }
  const reason = (body as { reason?: unknown } | null)?.reason;
  return new ApiError(response.status, undefined, detailOf(body), typeof reason === 'string' ? reason : undefined);
}

/**
 * The server's message for a failed `ApiError`, or `fallback` for any other
 * error or a response that carried no `detail`.
 */
export function errorDetail(error: unknown, fallback: string): string {
  return error instanceof ApiError && error.detail !== undefined ? error.detail : fallback;
}

/**
 * The FastAPI `{"detail": ...}` of a failed response's body: a string as is, a
 * 422 list of `{loc, msg, type}` joined from each `msg`. Anything else
 * (no usable detail) is `undefined`.
 */
function detailOf(body: unknown): string | undefined {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string') {
    return detail.trim() === '' ? undefined : detail;
  }
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item: unknown) => (item as { msg?: unknown } | null)?.msg)
      .filter((msg): msg is string => typeof msg === 'string' && msg !== '');
    return messages.length > 0 ? messages.join('; ') : undefined;
  }
  return undefined;
}

/** The `error` string of a JSON error body, or undefined when there is none. */
async function errorCodeOf(response: Response): Promise<string | undefined> {
  try {
    const body: unknown = await response.json();
    const code = (body as { error?: unknown } | null)?.error;
    return typeof code === 'string' ? code : undefined;
  } catch {
    return undefined;
  }
}

/**
 * Fetch with `credentials: 'include'`, normalise errors and return the JSON body as `T`.
 *
 * The session cookie is `HttpOnly`, so only the browser ever sees it. A 202, a
 * 204 or an empty 2xx body resolves to `undefined` (type such endpoints
 * `request<void>`) instead of failing in `JSON.parse`.
 */
export async function request<T>(url: string, init: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    credentials: 'include',
  });

  if (!response.ok) {
    if (response.status === 401) {
      throw new Unauthenticated(undefined, await errorCodeOf(response));
    }
    throw await apiErrorOf(response);
  }

  if (response.status === 202 || response.status === 204) {
    return undefined as T;
  }

  const contentLength = response.headers.get('content-length');
  if (contentLength === '0') {
    return undefined as T;
  }

  const text = await response.text();
  if (text.trim().length === 0) {
    return undefined as T;
  }

  try {
    return JSON.parse(text) as T;
  } catch {
    // A non-JSON 2xx body (e.g. a proxy error page) becomes an ApiError, not a raw SyntaxError.
    throw new ApiError(response.status, 'Server returned a non-JSON response');
  }
}
