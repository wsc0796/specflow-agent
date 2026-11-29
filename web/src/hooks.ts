import { useCallback, useEffect, useRef, useState } from "react";
import type { ApiClient } from "./api/client";

export function useResource<T>(
  client: ApiClient,
  path: string | null,
  interval = 0,
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(false);
  const [revision, refresh] = useState(0);
  const generation = useRef(0);
  const previousPath = useRef<string | null>(null);
  useEffect(() => {
    if (!path) {
      setData(null);
      setError(null);
      setLoading(false);
      return;
    }
    if (previousPath.current !== path) {
      setData(null);
      setError(null);
      previousPath.current = path;
    }
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController | undefined;
    const run = async () => {
      if (!active) return;
      const current = ++generation.current;
      controller = new AbortController();
      setLoading(true);
      try {
        const result = await client.get<T>(path, controller.signal);
        if (active && current === generation.current) {
          setData(result);
          setError(null);
        }
      } catch (e) {
        if (
          active &&
          current === generation.current &&
          !(e instanceof DOMException && e.name === "AbortError")
        )
          setError(e instanceof Error ? e : new Error("读取失败"));
      } finally {
        if (active && current === generation.current) setLoading(false);
        if (active && interval)
          timer = setTimeout(
            run,
            document.hidden ? Math.max(interval, 15_000) : interval,
          );
      }
    };
    void run();
    return () => {
      active = false;
      generation.current++;
      controller?.abort();
      clearTimeout(timer);
    };
  }, [client, path, interval, revision]);
  return {
    data: previousPath.current === path ? data : null,
    error: previousPath.current === path ? error : null,
    loading: Boolean(path && (previousPath.current !== path || loading)),
    refresh: useCallback(() => refresh((v) => v + 1), []),
  };
}
export function usePage(
  client: ApiClient,
  path: string | null,
  interval = 0,
  cursorParameter: "cursor" | "after" = "cursor",
) {
  const [position, setPosition] = useState<{
    scope: string | null;
    cursor: string | number | null;
    history: Array<string | number | null>;
  }>({ scope: path, cursor: null, history: [] });
  const current =
    position.scope === path
      ? position
      : { scope: path, cursor: null, history: [] };
  const fullPath =
    path && current.cursor != null
      ? `${path}${path.includes("?") ? "&" : "?"}${cursorParameter}=${encodeURIComponent(current.cursor)}`
      : path;
  const resource = useResource<unknown>(client, fullPath, interval);
  const nextCursor =
    resource.data && typeof resource.data === "object"
      ? (resource.data as { next_cursor?: string | number | null }).next_cursor
      : null;
  return {
    ...resource,
    page: current.history.length + 1,
    hasPrevious: current.history.length > 0,
    hasNext: nextCursor != null,
    next: () => {
      if (nextCursor != null)
        setPosition({
          scope: path,
          cursor: nextCursor,
          history: [...current.history, current.cursor],
        });
    },
    previous: () => {
      if (current.history.length)
        setPosition({
          scope: path,
          cursor: current.history.at(-1) ?? null,
          history: current.history.slice(0, -1),
        });
    },
  };
}
export function useRoute() {
  const read = () => location.hash.replace(/^#/, "") || "/projects";
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const change = () => setRoute(read());
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  return route;
}
export const navigate = (route: string) => {
  location.hash = route;
};
