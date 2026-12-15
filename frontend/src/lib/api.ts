import { useEffect, useState } from "react";

export const STATIC = import.meta.env.VITE_STATIC === "1";
const cache = new Map<string, unknown>();

export async function getJSON<T>(path: string): Promise<T> {
  if (cache.has(path)) return cache.get(path) as T;
  // Static snapshot build (VITE_STATIC=1): read bundled result files instead of the live API
  const url = STATIC ? `data/${path.replace(/^ticker\//, "tickers/")}.json` : `/api/${path}`;
  const r = await fetch(url);
  if (!r.ok) throw new Error(STATIC ? "not included in this snapshot (run the app locally for every ticker)"
    : (await r.json().catch(() => ({}))).detail ?? r.statusText);
  const j = (await r.json()) as T;
  cache.set(path, j);
  return j;
}

export function clearCache() {
  cache.clear();
}

/** What the API answers while a results file has not been built yet (api.py, _load). */
export const NOT_READY = "not available yet";

export function useApi<T>(path: string | null) {
  const [data, setData] = useState<T | null>(path && cache.has(path) ? (cache.get(path) as T) : null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!path) return;
    let live = true;
    setError(null);
    if (!cache.has(path)) setData(null);
    let timer: ReturnType<typeof setTimeout> | undefined;
    const load = () => getJSON<T>(path)
      .then((d) => { if (live) { setData(d); setError(null); } })
      .catch((e) => {
        if (!live) return;
        const msg = String(e.message ?? e);
        setError(msg);
        if (msg === NOT_READY) timer = setTimeout(load, 20000);   // being built: look again, so the page fills in by itself
      });
    load();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [path]);
  return { data, error };
}

/** Live data: fetched fresh every `everyMs` (never cached). In a published snapshot there is no server
 *  to ask, so the copy captured when the snapshot was built is shown once, with its own timestamp. */
export function useLive<T>(path: string | null, everyMs = 30000) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!path) { setData(null); return; }
    let live = true;
    const load = () => fetch(STATIC ? `data/${path.split("?")[0]}.json` : `/api/${path}`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(STATIC ? "live prices need the running app" : r.statusText))))
      .then((d) => { if (live) { setData(d as T); setError(null); } })
      .catch((e) => live && setError(String(e.message ?? e)));
    load();
    const id = STATIC ? undefined : setInterval(load, everyMs);
    return () => { live = false; if (id) clearInterval(id); };
  }, [path, everyMs]);
  return { data, error };
}

/** A link from the data files, only if it is an ordinary web address. News and filing links come from
 *  outside sources; anything else (javascript:, data:) is dropped so a bad feed cannot run code here. */
export function safeUrl(u: string | null | undefined): string | undefined {
  if (!u) return undefined;
  try {
    const x = new URL(u);
    return x.protocol === "https:" || x.protocol === "http:" ? x.href : undefined;
  } catch {
    return undefined;
  }
}
