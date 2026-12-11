"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

/** Fetch JSON from the API with loading/error state and optional polling. */
export function useApi<T = any>(path: string | null, pollMs = 0) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(!!path);
  const [updatedAt, setUpdatedAt] = useState<number | null>(null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    if (!path) return;
    try {
      const d = await api<T>(path);
      if (!alive.current) return;
      setData(d);
      setError(null);
      setUpdatedAt(Date.now());
    } catch (e) {
      if (alive.current) setError(e);
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    alive.current = true;
    setLoading(!!path);
    load();
    let t: ReturnType<typeof setInterval> | undefined;
    if (pollMs > 0) t = setInterval(() => document.visibilityState === "visible" && load(), pollMs);
    return () => {
      alive.current = false;
      if (t) clearInterval(t);
    };
  }, [load, path, pollMs]);

  return { data, error, loading, reload: load, setData, updatedAt };
}

/**
 * Live view: listens to the server's event stream and calls `onChange` as soon as new spans arrive
 * (at most about once a second). Returns whether the stream is connected and when data last arrived.
 */
export function useLiveStream(enabled: boolean, onChange: () => void, service?: string) {
  const [connected, setConnected] = useState(false);
  const [lastAt, setLastAt] = useState<number | null>(null);
  const cb = useRef(onChange);
  cb.current = onChange;
  useEffect(() => {
    if (!enabled || typeof EventSource === "undefined") { setConnected(false); return; }
    const es = new EventSource(`/api/v1/apm/live${service ? `?service=${encodeURIComponent(service)}` : ""}`);
    let timer: ReturnType<typeof setTimeout> | undefined;
    let lastRun = 0;
    const fire = () => {
      // several exports in one second become one refresh
      const wait = Math.max(0, 800 - (Date.now() - lastRun));
      if (timer) return;
      timer = setTimeout(() => { timer = undefined; lastRun = Date.now(); cb.current(); }, wait);
    };
    es.addEventListener("ready", () => setConnected(true));
    es.addEventListener("spans", () => { setLastAt(Date.now()); fire(); });
    es.onerror = () => setConnected(false); // the browser reconnects by itself
    return () => { es.close(); if (timer) clearTimeout(timer); setConnected(false); };
  }, [enabled, service]);
  return { connected, lastAt };
}
