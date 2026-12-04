"use client";

import { useParams } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { Button, Card, Empty, ErrorBox, Input, Notice, PageHeader, Pill, Select, Spinner } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { bytes, cleanLog, dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

type Line = { cursor: string; ts: string | null; stream: string | null; message: string };
type Page = { lines: Line[]; next_cursor: string; has_more: boolean; truncated: boolean; partial?: boolean; total_lines: number };
const MAX_LINES = 5000;
const POLL_MS = 3000;

export default function Logs() {
  const { id } = useParams<{ id: string }>();
  const { can, tz } = useSession();
  const c = useApi<any>(`/containers/${id}`);
  const dates = useApi<any>(`/containers/${id}/logs/dates`, 30000);
  const [date, setDate] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [lines, setLines] = useState<Line[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [meta, setMeta] = useState<{ truncated: boolean; partial?: boolean; total: number } | null>(null);
  const [paused, setPaused] = useState(false);
  const [utc, setUtc] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const stick = useRef(true);

  const today = dates.data?.today_utc as string | undefined;
  const live = !!date && date === today && !query;

  useEffect(() => {
    if (dates.data && !date) setDate(dates.data.today_utc);
  }, [dates.data, date]);

  const load = useCallback(async (mode: "reset" | "more" | "poll") => {
    if (!date) return;
    const params = new URLSearchParams({ date, limit: mode === "poll" ? "1000" : "500" });
    if (query) params.set("q", query);
    if (mode === "reset" && live) params.set("tail", "true");
    if (mode !== "reset" && cursor) params.set("cursor", cursor);
    if (mode !== "poll") setBusy(true);
    try {
      const r = await api<Page>(`/containers/${id}/logs?${params}`);
      setErr(null);
      setLines((prev) => (mode === "reset" ? r.lines : [...prev, ...r.lines]).slice(-MAX_LINES));
      setCursor(r.next_cursor);
      setHasMore(r.has_more);
      setMeta({ truncated: r.truncated, partial: r.partial, total: r.total_lines });
    } catch (e) {
      setErr(e);
      if (mode === "reset") setLines([]);
    } finally {
      setBusy(false);
    }
  }, [cursor, date, id, live, query]);

  // reload when date or search changes
  useEffect(() => {
    setLines([]);
    setCursor(null);
    stick.current = true;
    if (date) load("reset");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [date, query]);

  // live tail polling
  useEffect(() => {
    if (!live || paused) return;
    const t = setInterval(() => document.visibilityState === "visible" && load("poll"), POLL_MS);
    return () => clearInterval(t);
  }, [live, paused, load]);

  useEffect(() => {
    if (stick.current && box.current && live) box.current.scrollTop = box.current.scrollHeight;
  }, [lines, live]);

  if (c.loading || dates.loading) return <Spinner />;
  if (c.error || dates.error) return <ErrorBox error={c.error || dates.error} retry={() => { c.reload(); dates.reload(); }} />;
  const info = dates.data;
  const cont = c.data;
  const dayInfo = info.dates.find((d: any) => d.date === date);
  const fmtTs = (ts: string | null) => (ts ? (utc ? ts.replace("T", " ").slice(0, 23) + "Z" : dt(ts, tz, { dateStyle: undefined, timeStyle: undefined, hour: "2-digit", minute: "2-digit", second: "2-digit", fractionalSecondDigits: 3, hour12: false } as Intl.DateTimeFormatOptions)) : "");

  let state: React.ReactNode = null;
  if (!info.log_supported) state = <Empty title="Log driver not supported">This container uses the <code>{info.log_driver}</code> logging driver. CloudGuard reads logs from the <code>json-file</code>, <code>local</code> and <code>journald</code> drivers. See Help for how to change the driver.</Empty>;
  else if (!info.collection_enabled) state = <Empty title="Log collection is disabled">An admin turned off container log collection for this server or organization. Previously collected logs remain available until they expire.</Empty>;

  return (
    <>
      <PageHeader crumbs={[{ href: "/servers", label: "Servers" }, { href: `/servers/${cont.server.id}`, label: cont.server.name }, { href: `/servers/${cont.server.id}/containers`, label: "Containers" }, { href: `/containers/${id}`, label: cont.name }, { label: "Logs" }]}
        title={`Logs: ${cont.name}`} subtitle={<>Container <span className="font-mono">{cont.short_id}</span> on {cont.server.name} · {cont.image}</>} />
      <Notice>Logs are stored as one file per UTC day and kept for {info.retention_days} days (today and the previous {info.retention_days - 1} UTC dates). Older logs are deleted automatically and cannot be recovered.</Notice>
      {info.server_connection !== "online" && <Notice tone="amber">The agent on {cont.server.name} is {info.server_connection}. New log lines will appear when it reconnects.</Notice>}
      {cont.state === "removed" && <Notice tone="amber">This container has been removed; only retained logs are shown.</Notice>}
      {state || (
        <Card>
          <div className="mb-3 flex flex-wrap items-end gap-2">
            <label className="grid gap-1 text-sm"><span className="font-medium">UTC date</span>
              <Select id="log-date" value={date || ""} onChange={(e) => { setDate(e.target.value); setPaused(false); }}>
                {info.dates.map((d: any) => <option key={d.date} value={d.date}>{d.date}{d.date === today ? " (today)" : ""}{d.available ? ` · ${d.line_count.toLocaleString()} lines` : " · no logs"}</option>)}
              </Select>
            </label>
            <form className="flex flex-1 gap-2" onSubmit={(e) => { e.preventDefault(); setQuery(q.trim()); }}>
              <label className="grid flex-1 gap-1 text-sm"><span className="font-medium">Search this day</span>
                <Input id="log-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Text to find (case-insensitive)" maxLength={200} />
              </label>
              <Button type="submit" variant="secondary" className="self-end">Search</Button>
              {query && <Button type="button" variant="ghost" className="self-end" onClick={() => { setQ(""); setQuery(""); }}>Clear</Button>}
            </form>
            {live && <Button className="self-end" variant={paused ? "primary" : "secondary"} onClick={() => setPaused(!paused)}>{paused ? "Resume live" : "Pause"}</Button>}
            {can("operator") && dayInfo?.available && <a className="inline-flex min-h-10 items-center self-end rounded-lg border border-zinc-300 px-4 text-sm font-semibold hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800" href={`/api/v1/containers/${id}/logs/download?date=${date}`}>Download .log.gz</a>}
          </div>
          <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
            {live ? (paused ? <Pill tone="amber">Paused</Pill> : <Pill tone="green">Live · refreshes every {POLL_MS / 1000}s</Pill>) : query ? <Pill>Search results</Pill> : <Pill>History</Pill>}
            {dayInfo?.available && <span>{dayInfo.line_count.toLocaleString()} lines · {bytes(dayInfo.uncompressed_size)} · expires {dt(dayInfo.expires_at, tz)}</span>}
            {meta?.truncated && <Pill tone="amber">Some lines were dropped (volume limit)</Pill>}
            {meta?.partial && <Pill tone="red">Partial: some stored data could not be read</Pill>}
            {tz !== "UTC" && <label className="ml-auto flex items-center gap-1"><input type="checkbox" checked={utc} onChange={(e) => setUtc(e.target.checked)} /> Show times in UTC (instead of {tz})</label>}
          </div>
          <ErrorBox error={err} retry={() => load("reset")} />
          <div ref={box} onScroll={(e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}
            className="h-[60vh] min-h-72 overflow-auto rounded-lg bg-ink p-3 font-mono text-[13px] leading-relaxed text-zinc-200" role="log" aria-live={live && !paused ? "polite" : "off"}>
            {busy && lines.length === 0 ? <span className="text-zinc-400">Loading…</span> : lines.length === 0 ? (
              <span className="text-zinc-400">{query ? "No matching lines." : dayInfo?.available ? "No lines." : live ? "No logs for today yet. Lines appear within about 15 seconds of being written." : "No logs were collected for this date."}</span>
            ) : lines.map((l) => (
              <div key={l.cursor} className="whitespace-pre-wrap break-all">
                <span className="select-none text-emerald-400/80">{fmtTs(l.ts)} </span>
                {l.stream === "stderr" && <span className="select-none text-red-400">err </span>}
                <span className={l.stream === "stderr" ? "text-red-200" : undefined}>{cleanLog(l.message)}</span>
              </div>
            ))}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-zinc-500">
            <span>Showing {lines.length.toLocaleString()} lines{lines.length >= MAX_LINES ? ` (latest ${MAX_LINES.toLocaleString()} kept in view)` : ""}.</span>
            {!live && hasMore && <Button variant="secondary" disabled={busy} onClick={() => load("more")}>{busy ? "Loading…" : "Load more"}</Button>}
          </div>
        </Card>
      )}
    </>
  );
}
