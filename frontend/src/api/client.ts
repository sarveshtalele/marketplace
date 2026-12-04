export interface UserInfo {
  id: string;
  username: string;
  email: string;
  display_name: string;
  roles: string[];
  group_ids: string[];
  tenant_id: string;
  status: string;
}

export interface SetupStatus {
  setup_complete: boolean;
  auth_mode: string;
  env: string;
}

function getCookie(name: string): string {
  if (typeof document === "undefined") return "";
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return "";
}

export class ApiError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export async function apiRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const method = (init.method || "GET").toUpperCase();
  const headers = new Headers(init.headers || {});
  if (!headers.has("Content-Type") && init.body && typeof init.body === "string") {
    headers.set("Content-Type", "application/json");
  }
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCookie("marketplace_csrf");
    if (csrf) {
      headers.set("X-CSRF-Token", csrf);
    }
  }

  const resp = await fetch(path, {
    ...init,
    method,
    headers,
    credentials: "include",
  });

  if (!resp.ok) {
    let code = "http_error";
    let detail = resp.statusText || "Request failed";
    try {
      const body = await resp.json();
      code = body.error || body.code || code;
      detail = body.detail || body.message || detail;
    } catch {
      // keep default detail
    }
    throw new ApiError(resp.status, code, detail);
  }

  return (await resp.json()) as T;
}

export function hasAnyRole(user: UserInfo | null, allowed: string[]): boolean {
  if (!user) return false;
  return user.roles.some((r) => allowed.includes(r));
}
