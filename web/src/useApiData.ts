import { useEffect, useRef, useState } from "preact/hooks";
import { apiFetch } from "./api";

const SLOW_MS = 300;
// A phone keeps the installed app open for days; after this long its numbers are old.
export const STALE_AFTER_MS = 10 * 60_000;

/**
 * Loads a screen's data, again whenever the path (its day or period) changes, and again
 * when the app comes back to the front or online with numbers older than STALE_AFTER_MS or
 * saved ones.
 */
export function useApiData<T>(path: string) {
  const [shown, setShown] = useState<{ path: string; data: T } | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const shownPath = useRef<string | null>(null);
  const latestRequest = useRef(0);
  const loadedAt = useRef(0);

  const show = (data: T | null) => {
    shownPath.current = data && path;
    setShown(data && { path, data });
  };

  const load = async () => {
    const request = ++latestRequest.current;
    const isRefresh = shownPath.current === path;
    setRefreshing(isRefresh);
    setLoading(!isRefresh);

    // While another day loads, the previous one stays a moment, then the skeleton replaces it.
    const slow = isRefresh
      ? undefined
      : setTimeout(() => request === latestRequest.current && show(null), SLOW_MS);
    const res = await apiFetch<T>(path);
    clearTimeout(slow);
    // Another day was picked meanwhile: this answer would show its numbers under that date.
    if (request !== latestRequest.current) return;
    loadedAt.current = res.data && !res.isOffline ? Date.now() : 0;
    // A failed refresh keeps the numbers; another day's numbers must not stay after a failure.
    if (res.data || !isRefresh) show(res.data);
    setLoading(false);
    setRefreshing(false);
  };

  useEffect(() => {
    void load();
    const reloadOld = () => {
      if (document.visibilityState === "hidden") return;
      if (Date.now() - loadedAt.current >= STALE_AFTER_MS) void load();
    };
    document.addEventListener("visibilitychange", reloadOld);
    window.addEventListener("online", reloadOld);
    return () => {
      latestRequest.current++;
      document.removeEventListener("visibilitychange", reloadOld);
      window.removeEventListener("online", reloadOld);
    };
  }, [path]);

  return { data: shown?.data ?? null, loading, refreshing, refresh: load };
}
