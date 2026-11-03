/**
 * The Django API on the same origin (/api/v1/). Identity is the HttpOnly
 * session cookie set when the Communication Centre's entry pass is accepted;
 * this file never stores who the user is.
 */

const BASE = "/api/v1/";
const SIGNED_OUT_DETAIL = "Authentication credentials were not provided.";
const UNSAFE = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export class ApiError extends Error {
  readonly status: number;
  readonly data: unknown;

  constructor(status: number, message: string, data: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data;
  }
}

type Query = Record<string, string | number | boolean | null | undefined>;
type Options = { method?: string; body?: unknown; query?: Query };
export type Page<T> = { count: number; next: string | null; previous: string | null; results: T[] };

let csrfToken: string | null = null;

async function getCsrfToken(): Promise<string> {
  if (csrfToken) return csrfToken;
  const response = await fetch(`${BASE}auth/csrf/`, { credentials: "same-origin" });
  const data = (await response.json()) as { csrfToken: string };
  csrfToken = data.csrfToken;
  return csrfToken;
}

function messageFrom(status: number, data: unknown): string {
  if (status === 409)
    return "Someone else just updated this attendee. The list has been refreshed — please try again.";
  if (data && typeof data === "object") {
    const record = data as Record<string, unknown>;
    if (typeof record["detail"] === "string") return record["detail"];
    for (const value of Object.values(record)) {
      if (typeof value === "string") return value;
      if (Array.isArray(value) && typeof value[0] === "string") return value[0];
    }
  }
  if (Array.isArray(data) && typeof data[0] === "string") return data[0];
  if (status === 404) return "That record was not found, or is no longer in your calling list.";
  if (status === 403) return "You do not have permission to do that.";
  return "Something went wrong. Please try again.";
}

function urlFor(path: string, query?: Query) {
  const url = new URL(`${BASE}${path}`, window.location.origin);
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== null && value !== "")
      url.searchParams.set(key, String(value));
  }
  return url.toString();
}

export function signedOutUrl(reason = "signed_out") {
  return `/signed-out?reason=${encodeURIComponent(reason)}`;
}

export async function api<T>(path: string, options: Options = {}, retried = false): Promise<T> {
  const method = (options.method ?? "GET").toUpperCase();
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (UNSAFE.has(method)) headers["X-CSRFToken"] = await getCsrfToken();

  const response = await fetch(urlFor(path, options.query), {
    method,
    headers,
    credentials: "same-origin",
    ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
  });
  if (response.status === 204) return undefined as T;
  const data: unknown = await response.json().catch(() => null);
  if (response.ok) return data as T;

  const detail =
    data && typeof data === "object" ? (data as Record<string, unknown>)["detail"] : undefined;
  if (response.status === 403 && detail === SIGNED_OUT_DETAIL) {
    // The session expired or was never there: everyone enters from the Communication Centre.
    window.location.assign(signedOutUrl());
  } else if (
    response.status === 403 &&
    typeof detail === "string" &&
    detail.includes("CSRF") &&
    !retried
  ) {
    csrfToken = null;
    return api<T>(path, options, true);
  }
  throw new ApiError(response.status, messageFrom(response.status, data), data);
}

/** Every page of a list endpoint. */
export async function fetchAll<T>(path: string, query: Query = {}): Promise<T[]> {
  const results: T[] = [];
  for (let page = 1; ; page += 1) {
    const data = await api<Page<T>>(path, { query: { ...query, page, page_size: 1000 } });
    results.push(...data.results);
    if (!data.next) return results;
  }
}
