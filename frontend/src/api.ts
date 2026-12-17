/**
 * Typed browser API helpers for the TAIC SPA.
 *
 * All requests include the session cookie and, once a session has loaded, the
 * `X-CSRF-Token` header required by mutating backend routes.
 *
 * @module
 */
import type { AppSession } from "./types";

const ADMIN_ROOT = "/api/admin";
const API_ROOT = "/api";

/** Error returned by the API wrapper, preserving the HTTP status code. */
export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let csrfToken = "";

/** Store the CSRF token returned by `/api/session` for later requests. */
export function setCsrfToken(token: string): void {
  csrfToken = token;
}

/** Return the CSRF token currently held by this module. */
export function getCsrfToken(): string {
  return csrfToken;
}

/** Redirect the browser to App Service Easy Auth sign-in. */
export function redirectToLogin(): void {
  if (window.location.pathname.startsWith("/.auth/")) return;
  const target = `${window.location.pathname}${window.location.search}`;
  window.location.href = `/.auth/login/aad?post_login_redirect_uri=${encodeURIComponent(target)}`;
}

async function request<T>(
  root: string,
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (csrfToken) headers.set("X-CSRF-Token", csrfToken);

  const response = await fetch(`${root}${path}`, {
    ...options,
    credentials: "include",
    headers,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    if (response.status === 401) {
      redirectToLogin();
    }
    throw new ApiError(
      response.status,
      (body as { detail?: string }).detail ??
        `${response.status} ${response.statusText}`,
    );
  }
  return body as T;
}

/** Call an admin API route under `/api/admin`. */
export async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  return request<T>(ADMIN_ROOT, path, options);
}

/** Call a user-facing API route under `/api`. */
export async function appFetch<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  return request<T>(API_ROOT, path, options);
}

/** Load the current session and cache its CSRF token. */
export async function loadAppSession(): Promise<AppSession> {
  const session = await appFetch<AppSession>("/session");
  setCsrfToken(session.csrf_token);
  return session;
}

/** Build the admin conversation path for a username and conversation ID. */
export function conversationPath(username: string, id: string): string {
  return `/conversations/${encodeURIComponent(username)}/${encodeURIComponent(id)}`;
}

/** Build the raw-JSON download URL for a conversation. */
export function rawConversationUrl(username: string, id: string): string {
  return `${ADMIN_ROOT}${conversationPath(username, id)}/raw`;
}
