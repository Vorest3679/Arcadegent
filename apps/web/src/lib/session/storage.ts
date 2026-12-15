const ACTIVE_SESSION_ID_KEY = "arcadegent.chat.activeSessionId.v1";

let fallbackActiveSessionId: string | null = null;

function readLocalStorage(): Storage | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function normalizeStoredId(value: string | null): string | null {
  const normalized = value?.trim();
  return normalized ? normalized : null;
}

export function readStoredActiveSessionId(): string | null {
  const storage = readLocalStorage();
  if (!storage) {
    return fallbackActiveSessionId;
  }
  return normalizeStoredId(storage.getItem(ACTIVE_SESSION_ID_KEY));
}

export function writeStoredActiveSessionId(sessionId: string | null): void {
  fallbackActiveSessionId = normalizeStoredId(sessionId);
  const storage = readLocalStorage();
  if (!storage) {
    return;
  }
  try {
    if (fallbackActiveSessionId) {
      storage.setItem(ACTIVE_SESSION_ID_KEY, fallbackActiveSessionId);
    } else {
      storage.removeItem(ACTIVE_SESSION_ID_KEY);
    }
  } catch {
    // Keep the in-memory fallback so the active tab still behaves consistently.
  }
}
