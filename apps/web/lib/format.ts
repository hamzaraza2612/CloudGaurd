export function bytes(n: number | null | undefined, digits = 1): string {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  const u = ["B", "KB", "MB", "GB", "TB", "PB"];
  let i = 0;
  let v = Math.abs(n);
  while (v >= 1024 && i < u.length - 1) {
    v /= 1024;
    i++;
  }
  return `${(n < 0 ? -v : v).toFixed(i === 0 ? 0 : digits)} ${u[i]}`;
}

export function pct(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : `${v.toFixed(v >= 10 ? 0 : 1)}%`;
}

export function duration(sec: number | null | undefined): string {
  if (sec === null || sec === undefined) return "—";
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}

export function ago(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "never";
  const s = Math.round((now - new Date(iso).getTime()) / 1000);
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return `${Math.floor(s / 86400)} d ago`;
}

export function dt(iso: string | null | undefined, tz?: string, opts: Intl.DateTimeFormatOptions = {}): string {
  if (!iso) return "—";
  try {
    return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "medium", timeZone: tz || undefined, ...opts }).format(new Date(iso));
  } catch {
    return new Date(iso).toISOString();
  }
}

export function tzLabel(tz?: string): string {
  return tz || Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

// Remove ANSI/terminal control sequences from untrusted log text. Rendering is always as text (never HTML).
const ANSI = /[\u001b\u009b][[\]()#;?]*(?:(?:(?:[a-zA-Z\d]*(?:;[a-zA-Z\d]*)*)?\u0007)|(?:(?:\d{1,4}(?:;\d{0,4})*)?[\dA-PR-TZcf-ntqry=><~]))/g;
const CTRL = /[\u0000-\u0008\u000b-\u001f\u007f]/g;
export function cleanLog(s: string): string {
  return s.replace(ANSI, "").replace(CTRL, "");
}
