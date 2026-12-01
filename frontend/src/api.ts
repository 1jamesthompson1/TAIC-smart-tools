import type { AdminSession } from "./types";

const API_ROOT = "/api/admin";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

let csrfToken = "";

export function setCsrfToken(token: string): void {
  csrfToken = token;
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (csrfToken) headers.set("X-CSRF-Token", csrfToken);

  const response = await fetch(`${API_ROOT}${path}`, {
    ...options,
    credentials: "include",
    headers,
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new ApiError(
      response.status,
      (body as { detail?: string }).detail ??
        `${response.status} ${response.statusText}`,
    );
  }
  return body as T;
}

export async function loadSession(): Promise<AdminSession> {
  const session = await apiFetch<AdminSession>("/session");
  setCsrfToken(session.csrf_token);
  return session;
}

export function conversationPath(username: string, id: string): string {
  return `/conversations/${encodeURIComponent(username)}/${encodeURIComponent(id)}`;
}

export function rawConversationUrl(username: string, id: string): string {
  return `${API_ROOT}${conversationPath(username, id)}/raw`;
}
