/**
 * Persistent stale-while-revalidate view cache backed by `localStorage`.
 *
 * - Scoped per authenticated desktop account (`accountId`) so switching accounts
 *   or logging out never leaks cached data across users.
 * - Serves previously fetched data instantaneously on tab switch and app restart.
 * - Treats entries younger than `VIEW_CACHE_REFRESH_MS` (5 minutes) as fresh and
 *   triggers a silent background refresh only when an entry is at least 5 minutes old.
 */

export const VIEW_CACHE_REFRESH_MS = 5 * 60 * 1000;
export const VIEW_CACHE_STALE_BACKOFF_MS = 60 * 1000;
const STORAGE_PREFIX = "wsp.viewcache.v1.";
const INDEX_SUFFIX = "__index";
const MAX_ENTRIES_PER_ACCOUNT = 40;

let _sessionGen = 0;

/** Current cache session generation; increments on logout, 401 expiry, or auth/binding changes. */
export function getViewCacheSessionGen(): number {
  return _sessionGen;
}

/** Invalidate in-flight async cache writes from before a logout / account / auth change. */
export function bumpViewCacheSessionGen(): number {
  _sessionGen += 1;
  return _sessionGen;
}

export interface ViewCacheEntry<T> {
  data: T;
  /** Timestamp (ms) of when the underlying data was fetched (server timestamp when known). */
  fetchedAt: number;
  /** Timestamp (ms) of when this entry was saved into localStorage. */
  savedAt: number;
}

function safeStorage(): Storage | null {
  try {
    if (typeof window !== "undefined" && window.localStorage) {
      return window.localStorage;
    }
  } catch {
    /* private mode / blocked storage */
  }
  return null;
}

function scopePrefix(accountId?: string | null): string {
  const scope = accountId && accountId.trim() ? accountId.trim() : "default";
  return `${STORAGE_PREFIX}${scope}.`;
}

function fullKey(accountId: string | null | undefined, key: string): string {
  return `${scopePrefix(accountId)}${key}`;
}

function indexKey(accountId?: string | null): string {
  return `${scopePrefix(accountId)}${INDEX_SUFFIX}`;
}

function readIndex(storage: Storage, accountId?: string | null): string[] {
  try {
    const raw = storage.getItem(indexKey(accountId));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

function writeIndex(storage: Storage, accountId: string | null | undefined, keys: string[]): void {
  try {
    storage.setItem(indexKey(accountId), JSON.stringify(keys));
  } catch {
    /* ignore quota errors */
  }
}

export function readViewCache<T>(
  accountId: string | null | undefined,
  key: string
): ViewCacheEntry<T> | null {
  const storage = safeStorage();
  if (!storage) return null;
  try {
    const raw = storage.getItem(fullKey(accountId, key));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ViewCacheEntry<T>>;
    if (!parsed || typeof parsed !== "object" || !("data" in parsed)) return null;
    const fetchedAt = typeof parsed.fetchedAt === "number" && Number.isFinite(parsed.fetchedAt) ? parsed.fetchedAt : 0;
    const savedAt = typeof parsed.savedAt === "number" && Number.isFinite(parsed.savedAt) ? parsed.savedAt : fetchedAt;
    return { data: parsed.data as T, fetchedAt, savedAt };
  } catch {
    return null;
  }
}

export function writeViewCache<T>(
  accountId: string | null | undefined,
  key: string,
  data: T,
  fetchedAtMs?: number | null,
  expectedSessionGen?: number
): ViewCacheEntry<T> {
  const now = Date.now();
  const normalizedFetched =
    typeof fetchedAtMs === "number" && Number.isFinite(fetchedAtMs) && fetchedAtMs > 0
      ? Math.min(fetchedAtMs, now)
      : now;
  const entry: ViewCacheEntry<T> = {
    data,
    fetchedAt: normalizedFetched,
    savedAt: now,
  };
  if (expectedSessionGen !== undefined && expectedSessionGen !== _sessionGen) {
    return entry;
  }
  const storage = safeStorage();
  if (!storage) return entry;

  const targetKey = fullKey(accountId, key);
  const serialized = JSON.stringify(entry);
  const idx = readIndex(storage, accountId).filter((k) => k !== key);
  idx.push(key);

  // Evict oldest keys beyond cap before writing
  while (idx.length > MAX_ENTRIES_PER_ACCOUNT) {
    const oldest = idx.shift();
    if (oldest) {
      try {
        storage.removeItem(fullKey(accountId, oldest));
      } catch {
        /* ignore */
      }
    }
  }

  try {
    storage.setItem(targetKey, serialized);
    writeIndex(storage, accountId, idx);
  } catch {
    // QuotaExceededError: evict oldest half, then all view caches as fallback
    const evictCount = Math.max(1, Math.floor(idx.length / 2));
    for (let i = 0; i < evictCount && idx.length > 1; i++) {
      const oldest = idx.shift();
      if (oldest && oldest !== key) {
        try {
          storage.removeItem(fullKey(accountId, oldest));
        } catch {
          /* ignore */
        }
      }
    }
    try {
      storage.setItem(targetKey, serialized);
      writeIndex(storage, accountId, idx);
    } catch {
      clearAllViewCaches();
      try {
        storage.setItem(targetKey, serialized);
        writeIndex(storage, accountId, [key]);
      } catch {
        /* storage still full — skip persistence */
      }
    }
  }
  return entry;
}

export function removeViewCache(accountId: string | null | undefined, key: string): void {
  const storage = safeStorage();
  if (!storage) return;
  try {
    storage.removeItem(fullKey(accountId, key));
    const idx = readIndex(storage, accountId).filter((k) => k !== key);
    writeIndex(storage, accountId, idx);
  } catch {
    /* ignore */
  }
}

export function removeViewCacheByPrefix(accountId: string | null | undefined, keyPrefix: string): void {
  const storage = safeStorage();
  if (!storage) return;
  const fullPrefix = `${scopePrefix(accountId)}${keyPrefix}`;
  try {
    const toRemove: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const k = storage.key(i);
      if (k && k.startsWith(fullPrefix)) toRemove.push(k);
    }
    for (const k of toRemove) {
      storage.removeItem(k);
    }
    const idx = readIndex(storage, accountId).filter((k) => !k.startsWith(keyPrefix));
    writeIndex(storage, accountId, idx);
  } catch {
    /* ignore */
  }
}

export function clearAccountViewCache(accountId?: string | null): void {
  const storage = safeStorage();
  if (!storage) return;
  const prefix = scopePrefix(accountId);
  try {
    const toRemove: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const k = storage.key(i);
      if (k && k.startsWith(prefix)) toRemove.push(k);
    }
    for (const k of toRemove) {
      storage.removeItem(k);
    }
  } catch {
    /* ignore */
  }
}

export function clearAllViewCaches(): void {
  const storage = safeStorage();
  if (!storage) return;
  try {
    const toRemove: string[] = [];
    for (let i = 0; i < storage.length; i++) {
      const k = storage.key(i);
      if (k && k.startsWith(STORAGE_PREFIX)) toRemove.push(k);
    }
    for (const k of toRemove) {
      storage.removeItem(k);
    }
  } catch {
    /* ignore */
  }
}

export function isViewCacheStale(
  entry: Pick<ViewCacheEntry<unknown>, "fetchedAt" | "savedAt"> | null | undefined,
  nowMs = Date.now(),
  maxAgeMs = VIEW_CACHE_REFRESH_MS
): boolean {
  if (!entry) return true;
  if (nowMs - entry.fetchedAt < maxAgeMs) return false;
  // If the server itself returned stale data whose fetchedAt could not advance (e.g., expired WG token
  // or WG outage), apply a cooldown from savedAt so tab switches do not hammer the server repeatedly.
  if (entry.savedAt - entry.fetchedAt >= maxAgeMs && nowMs - entry.savedAt < VIEW_CACHE_STALE_BACKOFF_MS) {
    return false;
  }
  return true;
}

/** Convert an epoch-seconds timestamp from the backend into ms (or `undefined` if missing). */
export function serverSecondsToMs(sec: unknown): number | undefined {
  return typeof sec === "number" && Number.isFinite(sec) && sec > 0 ? Math.round(sec * 1000) : undefined;
}
