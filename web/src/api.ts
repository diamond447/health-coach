/**
 * API client with session expiry detection and error handling; the service worker answers
 * while offline.
 */

export interface ApiResult<T> {
  data: T | null;
  error: string | null;
  asOf: string | null;
  isOffline: boolean;
  sessionExpired: boolean;
  status?: number;
}

type Listener = () => void;

class ApiState {
  sessionExpired: boolean = false;
  isOffline: boolean = false;
  offlineAsOf: string | null = null;
  loadFailed: boolean = false;
  private listeners: Set<Listener> = new Set();

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  notify(): void {
    this.listeners.forEach((l) => l());
  }

  setSessionExpired(val: boolean): void {
    if (this.sessionExpired !== val) {
      this.sessionExpired = val;
      this.notify();
    }
  }

  setLoadFailed(val: boolean): void {
    if (this.loadFailed !== val) {
      this.loadFailed = val;
      this.notify();
    }
  }

  setOffline(offline: boolean, asOf?: string | null): void {
    let changed = false;
    if (this.isOffline !== offline) {
      this.isOffline = offline;
      changed = true;
    }
    if (asOf !== undefined && this.offlineAsOf !== asOf) {
      this.offlineAsOf = asOf;
      changed = true;
    }
    if (changed) {
      this.notify();
    }
  }
}

export const apiState = new ApiState();

// Monitor online/offline events
if (typeof window !== "undefined") {
  window.addEventListener("online", () => {
    apiState.setOffline(false);
  });
  window.addEventListener("offline", () => {
    apiState.setOffline(true);
  });
}

// Earlier versions kept every answer in localStorage for good, past the 12 hours the
// service worker allows. Its copies are the only ones now.
try {
  for (const key of Object.keys(localStorage)) {
    if (key.startsWith("healthstats_cache_")) localStorage.removeItem(key);
  }
} catch {
  // Storage may be disabled.
}

/**
 * Fetch a JSON API endpoint with error and session expiry handling.
 */
export async function apiFetch<T>(path: string): Promise<ApiResult<T>> {
  try {
    const res = await fetch(path, {
      headers: {
        Accept: "application/json",
      },
    });

    // Check for session expiry: 401, 403, or redirect
    if (res.status === 401 || res.status === 403 || res.redirected) {
      apiState.setSessionExpired(true);
      return {
        data: null,
        error: "Přihlášení vypršelo",
        asOf: null,
        isOffline: false,
        sessionExpired: true,
      };
    }

    const contentType = res.headers.get("content-type") || "";
    // If the proxy intercepted with an HTML login page or non-JSON response
    if (!contentType.includes("application/json")) {
      // If status is ok or redirect to html, it's proxy login
      apiState.setSessionExpired(true);
      return {
        data: null,
        error: "Přihlášení vypršelo",
        asOf: null,
        isOffline: false,
        sessionExpired: true,
      };
    }

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }

    const json = (await res.json()) as T & { as_of?: string };
    // Without a connection the service worker answers with a copy it saved.
    const isOffline = res.headers.get("x-sw-cached-at") !== null;
    apiState.setOffline(isOffline, isOffline ? json.as_of || null : undefined);
    apiState.setLoadFailed(false);

    return {
      data: json,
      error: null,
      asOf: json.as_of || null,
      isOffline,
      sessionExpired: false,
    };
  } catch (err: unknown) {
    // Network failure, or the service worker has no copy to answer with
    apiState.setOffline(true);
    apiState.setLoadFailed(true);
    return {
      data: null,
      error: err instanceof Error ? err.message : "Chyba sítě",
      asOf: null,
      isOffline: true,
      sessionExpired: false,
    };
  }
}

/**
 * Send a JSON API request (PUT, DELETE, etc.) with session expiry and error handling.
 * Never writes to offline cache.
 */
export async function apiSend<T>(
  method: "PUT" | "DELETE" | "POST",
  path: string,
  body?: unknown
): Promise<ApiResult<T>> {
  try {
    const headers: Record<string, string> = {
      Accept: "application/json",
      "X-Healthstats": "1",
    };
    if (body !== undefined && body !== null) {
      headers["Content-Type"] = "application/json";
    }

    const res = await fetch(path, {
      method,
      headers,
      body: body !== undefined && body !== null ? JSON.stringify(body) : undefined,
      redirect: "manual",
      keepalive: true, // finishes also when the page is left or reloaded meanwhile
    });

    // 1. Session expired on opaqueredirect, 401, or 403
    if (res.type === "opaqueredirect" || res.status === 401 || res.status === 403) {
      apiState.setSessionExpired(true);
      return {
        data: null,
        error: "Přihlášení vypršelo",
        asOf: null,
        isOffline: false,
        sessionExpired: true,
        status: res.status,
      };
    }

    // 2. Any 5xx: return error (save error line), never session banner
    if (res.status >= 500) {
      apiState.setOffline(false);
      return {
        data: null,
        error: "Nepodařilo se uložit, zkus to znovu",
        asOf: null,
        isOffline: false,
        sessionExpired: false,
        status: res.status,
      };
    }

    // 3. Non-JSON 2xx/3xx: session expired
    const contentType = res.headers.get("content-type") || "";
    if (res.status < 400 && !contentType.includes("application/json")) {
      apiState.setSessionExpired(true);
      return {
        data: null,
        error: "Přihlášení vypršelo",
        asOf: null,
        isOffline: false,
        sessionExpired: true,
        status: res.status,
      };
    }

    if (!res.ok) {
      apiState.setOffline(false);
      return {
        data: null,
        error: "Nepodařilo se uložit, zkus to znovu",
        asOf: null,
        isOffline: false,
        sessionExpired: false,
        status: res.status,
      };
    }

    const json = (await res.json()) as T & { as_of?: string };
    apiState.setOffline(false);

    return {
      data: json,
      error: null,
      asOf: json.as_of || null,
      isOffline: false,
      sessionExpired: false,
      status: res.status,
    };
  } catch (_err: unknown) {
    // Network failure or offline -> return error, never session banner
    apiState.setOffline(true);
    return {
      data: null,
      error: "Nepodařilo se uložit, zkus to znovu",
      asOf: null,
      isOffline: true,
      sessionExpired: false,
    };
  }
}
