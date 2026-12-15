const RECENT_SEARCHES_KEY = "arcadegent.arcade_recent_searches.v1";
const MAX_RECENT_SEARCHES = 8;
const RECENT_SEARCHES_TTL_MS = 7 * 24 * 60 * 60 * 1000;

type StoredSearchEnvelope = {
  savedAt: number;
  items: string[];
};

function canUseStorage(): boolean {
  return typeof window !== "undefined" && typeof window.localStorage !== "undefined";
}

function normalizeQuery(value: string): string {
  return value.trim().replace(/\s+/g, " ");
}

export function loadRecentArcadeSearches(): string[] {
  if (!canUseStorage()) {
    return [];
  }
  try {
    const raw = window.localStorage.getItem(RECENT_SEARCHES_KEY);
    if (!raw) {
      return [];
    }
    const parsed: unknown = JSON.parse(raw);
    let list: unknown[];
    if (Array.isArray(parsed)) {
      list = parsed;
    } else if (parsed && typeof parsed === "object" && "items" in parsed && Array.isArray((parsed as StoredSearchEnvelope).items)) {
      const envelope = parsed as Partial<StoredSearchEnvelope>;
      if (typeof envelope.savedAt === "number" && Date.now() - envelope.savedAt > RECENT_SEARCHES_TTL_MS) {
        window.localStorage.removeItem(RECENT_SEARCHES_KEY);
        return [];
      }
      list = envelope.items ?? [];
    } else {
      return [];
    }
    const seen = new Set<string>();
    const result: string[] = [];
    for (const item of list) {
      if (typeof item !== "string") {
        continue;
      }
      const cleaned = normalizeQuery(item);
      const key = cleaned.toLowerCase();
      if (!cleaned || seen.has(key)) {
        continue;
      }
      seen.add(key);
      result.push(cleaned);
      if (result.length >= MAX_RECENT_SEARCHES) {
        break;
      }
    }
    return result;
  } catch {
    return [];
  }
}

function persistRecentArcadeSearches(items: string[]): string[] {
  if (canUseStorage()) {
    try {
      const envelope: StoredSearchEnvelope = { savedAt: Date.now(), items };
      window.localStorage.setItem(RECENT_SEARCHES_KEY, JSON.stringify(envelope));
    } catch {
      // Ignore storage quota or private-mode errors.
    }
  }
  return items;
}

export function saveRecentArcadeSearch(query: string): string[] {
  const cleaned = normalizeQuery(query);
  const current = loadRecentArcadeSearches();
  if (!cleaned) {
    return current;
  }
  const key = cleaned.toLowerCase();
  const next = [cleaned, ...current.filter((item) => item.toLowerCase() !== key)].slice(0, MAX_RECENT_SEARCHES);
  return persistRecentArcadeSearches(next);
}

export function removeRecentArcadeSearch(query: string): string[] {
  const key = normalizeQuery(query).toLowerCase();
  const next = loadRecentArcadeSearches().filter((item) => item.toLowerCase() !== key);
  return persistRecentArcadeSearches(next);
}

export function clearRecentArcadeSearches(): string[] {
  if (canUseStorage()) {
    try {
      window.localStorage.removeItem(RECENT_SEARCHES_KEY);
    } catch {
      // Ignore storage access errors.
    }
  }
  return [];
}
