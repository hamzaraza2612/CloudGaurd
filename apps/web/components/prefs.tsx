"use client";

import { createContext, ReactNode, useContext, useEffect, useState } from "react";
import { cx } from "./ui";

/* ---------------------------------------------------------------- theme */

export function useTheme(): ["light" | "dark", (t: "light" | "dark") => void] {
  const [theme, setTheme] = useState<"light" | "dark">("dark");
  useEffect(() => setTheme(document.documentElement.classList.contains("dark") ? "dark" : "light"), []);
  const set = (t: "light" | "dark") => {
    document.documentElement.classList.toggle("dark", t === "dark");
    try { localStorage.setItem("cg-theme", t); } catch { /* private mode */ }
    setTheme(t);
  };
  return [theme, set];
}

export function ThemeToggle() {
  const [theme, set] = useTheme();
  const dark = theme === "dark";
  return (
    <button type="button" onClick={() => set(dark ? "light" : "dark")} aria-label={dark ? "Switch to light mode" : "Switch to dark mode"} title={dark ? "Light mode" : "Dark mode"}
      className="flex h-9 w-9 items-center justify-center rounded-lg text-zinc-500 hover:bg-zinc-100 hover:text-ink dark:hover:bg-zinc-800 dark:hover:text-zinc-100">
      {dark ? (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>
      ) : (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" /></svg>
      )}
    </button>
  );
}

/* ---------------------------------------------------------------- global time range */

export const RANGES = [
  { key: "live", label: "Live: last 5 minutes, updates as requests arrive", minutes: 5 },
  { key: "5m", label: "5 minutes", minutes: 5 },
  { key: "10m", label: "10 minutes", minutes: 10 },
  { key: "15m", label: "15 minutes", minutes: 15 },
  { key: "1h", label: "1 hour", minutes: 60 },
  { key: "6h", label: "6 hours", minutes: 360 },
  { key: "24h", label: "24 hours", minutes: 1440 },
  { key: "7d", label: "7 days", minutes: 10080 },
] as const;
export type RangeKey = (typeof RANGES)[number]["key"];

type TimeCtx = {
  range: RangeKey; minutes: number; setRange: (r: RangeKey) => void; serverRange: "1h" | "6h" | "24h" | "7d";
  /** true for the Live view */ live: boolean;
  /** how often pages should refresh, in ms */ poll: number;
};
const Ctx = createContext<TimeCtx>({ range: "1h", minutes: 60, setRange: () => {}, serverRange: "1h", live: false, poll: 30000 });

export function TimeProvider({ children }: { children: ReactNode }) {
  const [range, setR] = useState<RangeKey>("1h");
  useEffect(() => {
    try {
      const v = localStorage.getItem("cg-range") as RangeKey | null;
      if (v && RANGES.some((r) => r.key === v)) setR(v);
    } catch { /* ignore */ }
  }, []);
  const setRange = (r: RangeKey) => {
    setR(r);
    try { localStorage.setItem("cg-range", r); } catch { /* ignore */ }
  };
  const minutes = RANGES.find((r) => r.key === range)!.minutes;
  // the host metrics API has nothing shorter than an hour; short ranges use the 1-hour series
  const serverRange = minutes < 60 ? "1h" : (range as "1h" | "6h" | "24h" | "7d");
  const live = range === "live";
  // Live pages update from the server's event stream at once; polling is only a fallback
  const poll = live ? 30000 : minutes <= 15 ? 20000 : 60000;
  return <Ctx.Provider value={{ range, minutes, setRange, serverRange, live, poll }}>{children}</Ctx.Provider>;
}

export const useTimeRange = () => useContext(Ctx);

export function TimePicker({ className }: { className?: string }) {
  const { range, setRange } = useTimeRange();
  return (
    <div role="group" aria-label="Time range" className={cx("flex items-center gap-0.5 rounded-lg bg-zinc-100 p-0.5 text-xs dark:bg-zinc-900", className)}>
      {RANGES.map((r) => {
        const on = range === r.key;
        return (
          <button key={r.key} type="button" onClick={() => setRange(r.key)} aria-pressed={on} title={r.label}
            className={cx("flex min-h-8 items-center gap-1.5 rounded-md px-2.5 font-medium transition",
              on ? "bg-white text-ink shadow-sm dark:bg-zinc-700 dark:text-white" : "text-zinc-500 hover:text-ink dark:hover:text-zinc-100",
              r.key === "live" && "mr-1")}>
            {r.key === "live" ? (
              <>
                <span className="relative flex h-2 w-2" aria-hidden>
                  {on && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-red-500 opacity-75" />}
                  <span className={cx("relative inline-flex h-2 w-2 rounded-full", on ? "bg-red-500" : "bg-zinc-400")} />
                </span>
                Live
              </>
            ) : r.key}
          </button>
        );
      })}
    </div>
  );
}

/** Small "Live" badge for page headers: connected state and how fresh the data is. */
export function LiveBadge({ connected, lastAt }: { connected: boolean; lastAt: number | null }) {
  const [, force] = useState(0);
  useEffect(() => { const t = setInterval(() => force((n) => n + 1), 1000); return () => clearInterval(t); }, []);
  const secs = lastAt ? Math.round((Date.now() - lastAt) / 1000) : null;
  return (
    <span className={cx("flex items-center gap-2 text-sm", connected ? "text-red-600" : "text-zinc-500")} role="status">
      <span className="relative flex h-2 w-2" aria-hidden>
        {connected && <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-red-500 opacity-75" />}
        <span className={cx("relative inline-flex h-2 w-2 rounded-full", connected ? "bg-red-500" : "bg-zinc-400")} />
      </span>
      {connected ? (secs === null ? "Live · waiting for requests" : secs < 2 ? "Live · new data just now" : `Live · last data ${secs}s ago`) : "Connecting…"}
    </span>
  );
}
