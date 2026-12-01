/**
 * Last-seen data, so a returning user sees content immediately while fresh data loads.
 * Entries are scoped by user ID. Storage can be unavailable, so every access is guarded.
 */
const PREFIX = "griha:v1:";
const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

export function readCache<T>(userId: string, key: string): T | null {
  try {
    const raw = window.localStorage.getItem(`${PREFIX}${userId}:${key}`);
    if (!raw) return null;
    const { at, data } = JSON.parse(raw);
    return Date.now() - at < MAX_AGE_MS ? (data as T) : null;
  } catch {
    return null;
  }
}

export function writeCache(userId: string, key: string, data: unknown): void {
  try {
    window.localStorage.setItem(`${PREFIX}${userId}:${key}`, JSON.stringify({ at: Date.now(), data }));
  } catch {
    // Quota exceeded or storage blocked: caching is optional.
  }
}
