"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ReactNode, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity, Bell as BellIcon, Database, BookOpen, Boxes, Bug, ChevronDown, CreditCard, Gauge, Globe, LayoutDashboard, LayoutGrid, LogOut, LucideIcon, Menu,
  Network, PanelsTopLeft, PhoneCall, Waypoints, Radar, ScrollText, Search, Send, Server, Settings, Shield, Siren, SquareTerminal, Target, User, Users, Wrench,
} from "lucide-react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { ago } from "@/lib/format";
import { ThemeToggle, TimePicker } from "./prefs";
import { useSession } from "./session";
import { cx, Spinner } from "./ui";

/** Pages that chart over time and so show the time range picker. */
function usesTimeRange(path: string): boolean {
  if (path === "/dashboard" || path === "/infra" || path === "/traces" || path === "/browser" || path.startsWith("/browser/")) return true;
  if (path.startsWith("/servers/") || path.startsWith("/dashboards/")) return true;
  return (path === "/apm" || path.startsWith("/apm/")) && !path.startsWith("/apm/setup");
}

type NavItem = { href: string; label: string; icon: LucideIcon };
const NAV: { group?: string; items: NavItem[] }[] = [
  { items: [{ href: "/dashboard", label: "Overview", icon: LayoutDashboard }] },
  { group: "Infrastructure", items: [
    { href: "/infra", label: "Infra dashboard", icon: PanelsTopLeft },
    { href: "/servers", label: "Hosts & clusters", icon: Server },
    { href: "/containers", label: "Containers", icon: Boxes },
    { href: "/databases", label: "Databases & services", icon: Database },
    { href: "/uptime", label: "Uptime & checks", icon: Radar },
  ] },
  { group: "Applications", items: [
    { href: "/apm", label: "APM services", icon: Activity },
    { href: "/traces", label: "Traces", icon: Waypoints },
    { href: "/apm/map", label: "Service map", icon: Network },
    { href: "/errors", label: "Errors", icon: Bug },
    { href: "/browser", label: "Browser (RUM)", icon: Globe },
  ] },
  { group: "Explore", items: [
    { href: "/logs", label: "Logs", icon: ScrollText },
    { href: "/query", label: "Query", icon: SquareTerminal },
    { href: "/dashboards", label: "Dashboards", icon: LayoutGrid },
    { href: "/slos", label: "SLOs", icon: Target },
  ] },
  { group: "Alerting", items: [
    { href: "/alerts", label: "Alerts", icon: Siren },
    { href: "/oncall", label: "On-call", icon: PhoneCall },
    { href: "/maintenance", label: "Maintenance", icon: Wrench },
    { href: "/channels", label: "Alert channels", icon: Send },
  ] },
  { group: "Manage", items: [
    { href: "/team", label: "Team", icon: Users },
    { href: "/billing", label: "Subscription", icon: CreditCard },
    { href: "/settings", label: "Settings", icon: Settings },
    { href: "/help", label: "Help & install", icon: BookOpen },
  ] },
];

export function Logo({ dark = false }: { dark?: boolean }) {
  return (
    <span className={cx("flex items-center gap-2 text-[15px] font-semibold tracking-tight", dark ? "text-white" : "")}>
      <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden><path d="M12 2 3 6v6c0 5 4 9 9 10 5-1 9-5 9-10V6z" fill="#00a862" /><path d="m8 12 3 3 5-6" stroke="#fff" strokeWidth="2.2" fill="none" /></svg>
      CloudGuard
    </span>
  );
}

/** Closes a drop-down when the user clicks outside it or presses Escape. */
function useDismiss(open: boolean, close: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) close(); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") close(); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open, close]);
  return ref;
}

const iconBtn = "relative flex h-9 w-9 items-center justify-center rounded-lg text-zinc-500 hover:bg-zinc-100 hover:text-ink dark:hover:bg-zinc-800 dark:hover:text-zinc-100";
const menuCls = "absolute right-0 z-30 mt-2 rounded-xl border border-zinc-200 bg-white p-1.5 shadow-xl shadow-black/5 dark:border-zinc-800 dark:bg-zinc-900 dark:shadow-black/40";

function Bell() {
  const { data, reload } = useApi<{ unread: number; items: { id: string; title: string; alert_id: string | null; created_at: string; read: boolean }[] }>("/notifications", 30000);
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));
  return (
    <div className="relative" ref={ref}>
      <button aria-label={`Notifications (${data?.unread ?? 0} unread)`} aria-expanded={open} onClick={() => setOpen(!open)} className={iconBtn}>
        <BellIcon size={18} aria-hidden />
        {!!data?.unread && <span className="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-red-600 px-1 text-center text-[10px] font-bold leading-4 text-white">{data.unread > 99 ? "99+" : data.unread}</span>}
      </button>
      {open && (
        <div className={cx(menuCls, "w-80")}>
          <div className="flex items-center justify-between px-2 py-1.5">
            <span className="text-sm font-semibold">Notifications</span>
            <button className="text-xs font-medium text-brand hover:underline" onClick={async () => { await api("/notifications/read-all", { method: "POST" }); reload(); }}>Mark all read</button>
          </div>
          <ul className="max-h-80 overflow-auto">
            {(data?.items || []).length === 0 && <li className="px-2 py-6 text-center text-sm text-zinc-500">You are all caught up.</li>}
            {data?.items.map((n) => (
              <li key={n.id}>
                <Link onClick={() => setOpen(false)} href={n.alert_id ? `/alerts/${n.alert_id}` : "/alerts"} className="flex gap-2 rounded-lg px-2 py-2 text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800">
                  <span className={cx("mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full", n.read ? "bg-transparent" : "bg-brand")} />
                  <span className={cx("min-w-0", !n.read && "font-semibold")}>{n.title}<span className="block text-xs font-normal text-zinc-500">{ago(n.created_at)}</span></span>
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function initials(s: string) {
  const parts = s.replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] || "?") + (parts[1]?.[0] || "")).toUpperCase();
}

function UserMenu({ name, email, role }: { name: string; email: string; role: string }) {
  const [open, setOpen] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));
  const item = "flex w-full items-center gap-2 rounded-lg px-2 py-2 text-left text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800";
  return (
    <div className="relative" ref={ref}>
      <button aria-label="Account menu" aria-expanded={open} onClick={() => setOpen(!open)} className="flex items-center gap-1.5 rounded-lg py-1 pl-1 pr-1.5 hover:bg-zinc-100 dark:hover:bg-zinc-800">
        <span className="flex h-7 w-7 items-center justify-center rounded-full bg-gradient-to-br from-brand to-teal-600 text-[11px] font-bold text-white">{initials(name || email)}</span>
        <ChevronDown size={14} className="text-zinc-500" aria-hidden />
      </button>
      {open && (
        <div className={cx(menuCls, "w-60")}>
          <div className="border-b border-zinc-100 px-2 pb-2 pt-1 dark:border-zinc-800">
            <div className="truncate text-sm font-semibold">{name || email}</div>
            <div className="truncate text-xs text-zinc-500">{email}</div>
            <div className="mt-1 text-[11px] font-medium uppercase tracking-wide text-zinc-500">{role}</div>
          </div>
          <div className="pt-1">
            <Link href="/profile" onClick={() => setOpen(false)} className={item}><User size={15} aria-hidden />Profile & security</Link>
            <Link href="/settings" onClick={() => setOpen(false)} className={item}><Settings size={15} aria-hidden />Settings</Link>
            <Link href="/help" onClick={() => setOpen(false)} className={item}><BookOpen size={15} aria-hidden />Help & install</Link>
            <button className={cx(item, "text-red-600")} onClick={async () => { await api("/auth/logout", { method: "POST" }).catch(() => {}); window.location.href = "/signin"; }}><LogOut size={15} aria-hidden />Sign out</button>
          </div>
        </div>
      )}
    </div>
  );
}

type Hit = { href: string; label: string; sub: string; icon: LucideIcon };

/** Ctrl/⌘+K jump-to: pages, hosts, APM services and containers. */
function CommandPalette({ open, onClose, nav }: { open: boolean; onClose: () => void; nav: NavItem[] }) {
  const router = useRouter();
  const [q, setQ] = useState("");
  const [sel, setSel] = useState(0);
  const [extra, setExtra] = useState<Hit[]>([]);
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!open) return;
    setQ(""); setSel(0);
    setTimeout(() => input.current?.focus(), 0);
    Promise.allSettled([api<any>("/servers"), api<any>("/apm/services?minutes=1440"), api<any>("/containers")]).then(([s, a, c]) => {
      const out: Hit[] = [];
      if (s.status === "fulfilled") s.value.items.forEach((x: any) => out.push({ href: `/servers/${x.id}`, label: x.name, sub: `Host · ${x.connection}`, icon: Server }));
      if (a.status === "fulfilled") a.value.items.forEach((x: any) => out.push({ href: `/apm/${encodeURIComponent(x.service)}`, label: x.service, sub: "APM service", icon: Activity }));
      if (c.status === "fulfilled") c.value.items.forEach((x: any) => out.push({ href: `/containers/${x.id}`, label: x.name, sub: `Container · ${x.server || ""}`, icon: Boxes }));
      setExtra(out);
    });
  }, [open]);
  const hits = useMemo(() => {
    const all: Hit[] = [...nav.map((n) => ({ href: n.href, label: n.label, sub: "Page", icon: n.icon })), ...extra];
    const t = q.trim().toLowerCase();
    return (t ? all.filter((h) => h.label.toLowerCase().includes(t) || h.sub.toLowerCase().includes(t)) : all).slice(0, 12);
  }, [q, extra, nav]);
  if (!open) return null;
  const go = (h?: Hit) => { if (h) { router.push(h.href); onClose(); } };
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 p-4 pt-[12vh] backdrop-blur-sm" onMouseDown={onClose}>
      <div role="dialog" aria-label="Search" className="w-full max-w-xl overflow-hidden rounded-2xl border border-zinc-200 bg-white shadow-2xl dark:border-zinc-800 dark:bg-zinc-900" onMouseDown={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-zinc-200 px-4 dark:border-zinc-800">
          <Search size={16} className="text-zinc-500" aria-hidden />
          <input ref={input} value={q} onChange={(e) => { setQ(e.target.value); setSel(0); }} placeholder="Jump to a page, host, service or container…" aria-label="Search"
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              else if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(s + 1, hits.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(s - 1, 0)); }
              else if (e.key === "Enter") go(hits[sel]);
            }}
            className="h-12 w-full bg-transparent text-sm outline-none focus-visible:outline-none" />
          <kbd className="rounded border border-zinc-200 px-1.5 text-[10px] text-zinc-500 dark:border-zinc-700">Esc</kbd>
        </div>
        <ul className="max-h-[50vh] overflow-auto p-1.5">
          {hits.length === 0 && <li className="px-3 py-6 text-center text-sm text-zinc-500">No matches</li>}
          {hits.map((h, i) => (
            <li key={h.href + i}>
              <button onMouseEnter={() => setSel(i)} onClick={() => go(h)} className={cx("flex w-full items-center gap-3 rounded-lg px-3 py-2 text-left text-sm", i === sel && "bg-zinc-100 dark:bg-zinc-800")}>
                <h.icon size={16} className="shrink-0 text-zinc-500" aria-hidden />
                <span className="min-w-0 flex-1 truncate font-medium">{h.label}</span>
                <span className="shrink-0 text-xs text-zinc-500">{h.sub}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { me, reload } = useSession();
  const path = usePathname();
  const router = useRouter();
  const [menu, setMenu] = useState(false);
  const [palette, setPalette] = useState(false);
  useEffect(() => setMenu(false), [path]);
  useEffect(() => {
    if (me && !me.active_organization) router.replace("/onboarding");
    // an organization that requires 2FA blocks every page until the user turns it on
    else if (me?.mfa_setup_required && path !== "/profile") router.replace("/profile");
  }, [me, router, path]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette((p) => !p); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  if (!me || !me.active_organization) return <div className="p-8"><Spinner /></div>;
  const org = me.active_organization;
  const company = me.edition === "company";
  // a company install has no plans or billing, and the platform admin page manages plans
  const base = company ? NAV.map((g) => ({ ...g, items: g.items.filter((i) => i.href !== "/billing") })) : NAV;
  const nav = me.user.is_platform_admin && !company ? [...base, { group: "Platform", items: [{ href: "/admin", label: "Platform admin", icon: Shield }] }] : base;
  const flat = nav.flatMap((g) => g.items);
  const allHrefs = flat.map((i) => i.href);
  // most specific match wins, so /apm/map does not also light up /apm
  // the time range only matters on pages that chart over time
  const timed = usesTimeRange(path);
  const active = (href: string) => {
    const hit = path === href || path.startsWith(href + "/");
    return hit && !allHrefs.some((h) => h !== href && h.startsWith(href + "/") && (path === h || path.startsWith(h + "/")));
  };

  return (
    <div className="min-h-screen md:grid md:grid-cols-[232px_minmax(0,1fr)]">
      <aside className={cx("border-r border-white/[0.06] bg-[#080b12] text-zinc-300 md:sticky md:top-0 md:flex md:h-screen md:flex-col", menu ? "block" : "hidden")}>
        <div className="hidden h-14 items-center px-4 md:flex"><Logo dark /></div>
        <div className="px-3 pb-2">
          <button onClick={() => setPalette(true)} className="flex h-9 w-full items-center gap-2 rounded-lg border border-white/[0.08] bg-white/[0.03] px-2.5 text-[13px] text-zinc-400 hover:border-white/15 hover:text-zinc-200">
            <Search size={14} aria-hidden /><span className="flex-1 text-left">Search</span>
            <kbd className="rounded border border-white/10 px-1 font-sans text-[10px] text-zinc-500">Ctrl K</kbd>
          </button>
        </div>
        <nav aria-label="Main" className="thin-scroll grid flex-1 content-start gap-4 overflow-y-auto px-3 pb-3 pt-1">
          {nav.map((g, gi) => (
            <div key={gi} className="grid gap-px">
              {g.group && <div className="px-2.5 pb-1 text-[10.5px] font-semibold uppercase tracking-[0.08em] text-zinc-500">{g.group}</div>}
              {g.items.map((n) => {
                const on = active(n.href);
                return (
                  <Link key={n.href} href={n.href} aria-current={on ? "page" : undefined}
                    className={cx("group relative flex items-center gap-2.5 rounded-md px-2.5 py-[7px] text-[13px] transition-colors",
                      on ? "bg-white/[0.07] font-medium text-white" : "text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-100")}>
                    {on && <span aria-hidden className="absolute -left-3 top-1.5 bottom-1.5 w-[3px] rounded-r bg-brand" />}
                    <n.icon size={16} strokeWidth={on ? 2.2 : 1.8} className={on ? "text-brand-bright" : "text-zinc-500 group-hover:text-zinc-300"} aria-hidden />
                    {n.label}
                  </Link>
                );
              })}
            </div>
          ))}
        </nav>
        <div className="border-t border-white/[0.06] p-3">
          {me.organizations.length > 1 ? (
            <label className="block text-[11px] text-zinc-500">Organization
              <select value={org.id} onChange={async (e) => { await api(`/organizations/${e.target.value}/switch`, { method: "POST" }); await reload(); router.push("/dashboard"); }} className="mt-1 w-full rounded-md border border-white/10 bg-transparent px-2 py-1.5 text-sm text-white">
                {me.organizations.map((o) => <option key={o.id} value={o.id} className="text-ink">{o.name}</option>)}
              </select>
            </label>
          ) : (
            <div className="flex items-center gap-2">
              <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-white/[0.06] text-xs font-bold text-white">{initials(org.name)}</span>
              <div className="min-w-0"><div className="truncate text-sm font-medium text-white">{org.name}</div><div className="text-[11px] capitalize text-zinc-500">{company ? "Company edition" : org.role}</div></div>
            </div>
          )}
        </div>
      </aside>
      <div className="min-w-0">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-2 border-b border-zinc-200 bg-white/85 px-4 backdrop-blur-md dark:border-zinc-800/80 dark:bg-zinc-950/85 md:px-6">
          <div className="flex min-w-0 items-center gap-2">
            <button className={cx(iconBtn, "md:hidden")} aria-label="Toggle menu" aria-expanded={menu} onClick={() => setMenu(!menu)}><Menu size={20} aria-hidden /></button>
            <span className="md:hidden"><Logo /></span>
            <span className="hidden items-center gap-1.5 text-xs text-zinc-500 md:flex"><Gauge size={14} aria-hidden />{flat.find((n) => active(n.href))?.label || ""}</span>
          </div>
          <div className="flex items-center gap-1">
            {timed && <TimePicker className="mr-2 hidden lg:flex" />}
            <button className={cx(iconBtn, "md:hidden")} aria-label="Search" onClick={() => setPalette(true)}><Search size={18} aria-hidden /></button>
            <ThemeToggle />
            <Bell />
            <div className="mx-1 h-6 w-px bg-zinc-200 dark:bg-zinc-800" />
            <UserMenu name={me.user.name || ""} email={me.user.email} role={org.role} />
          </div>
        </header>
        {!me.user.email_verified && me.email_configured && (
          <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200">
            Please verify your email address. <button className="font-semibold underline" onClick={() => api("/auth/resend-verification", { method: "POST" })}>Resend link</button>
          </div>
        )}
        {timed && <div className="overflow-x-auto border-b border-zinc-200 px-4 py-2 lg:hidden dark:border-zinc-800"><TimePicker className="w-fit" /></div>}
        <main className="mx-auto max-w-[1440px] px-4 py-6 md:px-6">{children}</main>
      </div>
      <CommandPalette open={palette} onClose={() => setPalette(false)} nav={flat} />
    </div>
  );
}
