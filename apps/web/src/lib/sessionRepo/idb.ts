const DB_NAME = "arcadegent_sessions_v1";
const DB_VERSION = 1;
const DIAGNOSTICS_MAX_ENTRIES = 500;

export const STORE_SUMMARIES = "summaries" as const;
export const STORE_SESSIONS = "sessions" as const;
export const STORE_PENDING = "pending" as const;
export const STORE_META = "meta" as const;
export const STORE_DIAGNOSTICS = "diagnostics" as const;

export type StoreName =
  | typeof STORE_SUMMARIES
  | typeof STORE_SESSIONS
  | typeof STORE_PENDING
  | typeof STORE_META
  | typeof STORE_DIAGNOSTICS;

export type DiagnosticEntry = {
  id?: number;
  at: string;
  event: string;
  session_ref?: string;
  code?: string;
};

let dbPromise: Promise<IDBDatabase> | null = null;
let persistenceRequested = false;

function generateDeviceId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `dev_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

export function requestPersistentStorageOnce(): void {
  if (persistenceRequested || typeof navigator === "undefined") {
    return;
  }
  persistenceRequested = true;
  try {
    const persist = navigator.storage?.persist;
    if (typeof persist === "function") {
      void persist.call(navigator.storage).catch(() => undefined);
    }
  } catch {
    // Ignore unsupported storage manager environments.
  }
}

export function idbRequest<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise<T>((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("IndexedDB request failed"));
  });
}

export function txComplete(tx: IDBTransaction): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onabort = () => reject(tx.error ?? new Error("IndexedDB transaction aborted"));
    tx.onerror = () => reject(tx.error ?? new Error("IndexedDB transaction failed"));
  });
}

export function openSessionDb(): Promise<IDBDatabase> {
  if (dbPromise) {
    return dbPromise;
  }
  dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
    if (typeof indexedDB === "undefined") {
      reject(new Error("IndexedDB is not available in this browser"));
      return;
    }
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_SUMMARIES)) {
        const summaries = db.createObjectStore(STORE_SUMMARIES, { keyPath: "session_id" });
        summaries.createIndex("updated_at", "updated_at", { unique: false });
      }
      if (!db.objectStoreNames.contains(STORE_SESSIONS)) {
        db.createObjectStore(STORE_SESSIONS, { keyPath: "session_id" });
      }
      if (!db.objectStoreNames.contains(STORE_PENDING)) {
        db.createObjectStore(STORE_PENDING, { keyPath: "session_id" });
      }
      if (!db.objectStoreNames.contains(STORE_META)) {
        db.createObjectStore(STORE_META, { keyPath: "key" });
      }
      if (!db.objectStoreNames.contains(STORE_DIAGNOSTICS)) {
        db.createObjectStore(STORE_DIAGNOSTICS, { keyPath: "id", autoIncrement: true });
      }
    };
    request.onsuccess = () => {
      const db = request.result;
      db.onversionchange = () => {
        db.close();
        dbPromise = null;
      };
      void ensureMetaInitialized(db).finally(() => resolve(db));
    };
    request.onerror = () => {
      dbPromise = null;
      reject(request.error ?? new Error("Failed to open IndexedDB"));
    };
  });
  return dbPromise;
}

async function ensureMetaInitialized(db: IDBDatabase): Promise<void> {
  try {
    const tx = db.transaction([STORE_META], "readwrite");
    const meta = tx.objectStore(STORE_META);
    const version = await idbRequest(meta.get("schema_version"));
    if (!version) {
      meta.put({ key: "schema_version", value: DB_VERSION });
    }
    const device = await idbRequest(meta.get("device_id"));
    if (!device) {
      meta.put({ key: "device_id", value: generateDeviceId() });
    }
    await txComplete(tx);
  } catch {
    // Non-fatal metadata initialization failure.
  }
}

export async function recordMetaErrorCode(code: string | null): Promise<void> {
  try {
    const db = await openSessionDb();
    const tx = db.transaction([STORE_META], "readwrite");
    tx.objectStore(STORE_META).put({ key: "last_error_code", value: code });
    await txComplete(tx);
  } catch {
    // Best-effort diagnostics only.
  }
}

export async function appendDiagnostic(entry: Omit<DiagnosticEntry, "id" | "at">): Promise<void> {
  try {
    const db = await openSessionDb();
    const tx = db.transaction([STORE_DIAGNOSTICS], "readwrite");
    const store = tx.objectStore(STORE_DIAGNOSTICS);
    store.add({
      at: new Date().toISOString(),
      event: entry.event,
      session_ref: entry.session_ref ? entry.session_ref.slice(0, 12) : undefined,
      code: entry.code
    });
    const count = await idbRequest(store.count());
    if (count > DIAGNOSTICS_MAX_ENTRIES) {
      const excess = count - DIAGNOSTICS_MAX_ENTRIES;
      const keys = await idbRequest(store.getAllKeys(undefined, excess));
      for (const key of keys) {
        store.delete(key);
      }
    }
    await txComplete(tx);
  } catch {
    // Diagnostics must never break main session operations.
  }
}
