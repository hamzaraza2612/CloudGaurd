"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ReactNode, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { ago } from "@/lib/format";
import { ThemeToggle, TimePicker } from "./prefs";
import { useSession } from "./session";
import { cx, Spinner } from "./ui";

type NavItem = { href: string; label: string };
const NAV: { group?: string; items: NavItem[] }[] = [
  { items: [{ href: "/dashboard", label: "Overview" }] },
  { group: "Infrastructure", items: [{ href: "/servers", label: "Servers & clusters" }, { href: "/uptime", label: "Uptime & checks" }] },
  { group: "Applications", items: [{ href: "/apm", label: "APM services" }, { href: "/apm/map", label: "Service map" }, { href: "/errors", label: "Errors" }, { href: "/browser", label: "Browser (RUM)" }] },
  { group: "Explore", items: [{ href: "/logs", label: "Logs" }, { href: "/query", label: "Query" }, { href: "/dashboards", label: "Dashboards" }, { href: "/slos", label: "SLOs" }] },
  { group: "Alerting", items: [{ href: "/alerts", label: "Alerts" }, { href: "/channels", label: "Alert channels" }] },
  { group: "Account", items: [{ href: "/team", label: "Team" }, { href: "/billing", label: "Subscription" }, { href: "/settings", label: "Settings" }, { href: "/help", label: "Help & install" }] },
];

export function Logo({ dark = false }: { dark?: boolean }) {
  return (
    <span className={cx("flex items-center gap-2 text-lg font-bold tracking-tight", dark ? "text-white" : "")}>
      <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden><path d="M12 2 3 6v6c0 5 4 9 9 10 5-1 9-5 9-10V6z" fill="#00a862" /><path d="m8 12 3 3 5-6" stroke="#fff" strokeWidth="2.2" fill="none" /></svg>
      CloudGuard
    </span>
  );
}

function Bell() {
  const { data, reload } = useApi<{ unread: number; items: { id: string; title: string; alert_id: string | null; created_at: string; read: boolean }[] }>("/notifications", 30000);
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button aria-label={`Notifications (${data?.unread ?? 0} unread)`} onClick={() => setOpen(!open)} className="relative flex h-10 w-10 items-center justify-center rounded-lg hover:bg-zinc-100 dark:hover:bg-zinc-800">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9M13.7 21a2 2 0 0 1-3.4 0" /></svg>
        {!!data?.unread && <span className="absolute right-1 top-1 min-w-4 rounded-full bg-red-600 px-1 text-[11px] font-bold text-white">{data.unread > 99 ? "99+" : data.unread}</span>}
      </button>
      {open && (
        <div className="absolute right-0 z-30 mt-2 w-80 rounded-xl border border-zinc-200 bg-white p-2 shadow-lg dark:border-zinc-800 dark:bg-zinc-900">
          <div className="flex items-center justify-between px-2 py-1">
            <span className="text-sm font-semibold">Notifications</span>
            <button className="text-xs text-brand hover:underline" onClick={async () => { await api("/notifications/read-all", { method: "POST" }); reload(); }}>Mark all read</button>
          </div>
          <ul className="max-h-80 overflow-auto">
            {(data?.items || []).length === 0 && <li className="px-2 py-4 text-sm text-zinc-500">No notifications yet.</li>}
            {data?.items.map((n) => (
              <li key={n.id}>
                <Link onClick={() => setOpen(false)} href={n.alert_id ? `/alerts/${n.alert_id}` : "/alerts"} className={cx("block rounded-lg px-2 py-2 text-sm hover:bg-zinc-50 dark:hover:bg-zinc-800", !n.read && "font-semibold")}>
                  {n.title}
                  <span className="block text-xs font-normal text-zinc-500">{ago(n.created_at)}</span>
                </Link>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const { me, reload } = useSession();
  const path = usePathname();
  const router = useRouter();
  const [menu, setMenu] = useState(false);
  useEffect(() => setMenu(false), [path]);
  useEffect(() => {
    if (me && !me.active_organization) router.replace("/onboarding");
  }, [me, router]);
  if (!me || !me.active_organization) return <div className="p-8"><Spinner /></div>;
  const org = me.active_organization;
  const nav = me.user.is_platform_admin ? [...NAV, { group: "Platform", items: [{ href: "/admin", label: "Platform admin" }] }] : NAV;
  const allHrefs = nav.flatMap((g) => g.items.map((i) => i.href));
  // most specific match wins, so /apm/map does not also light up /apm
  const active = (href: string) => {
    const hit = path === href || path.startsWith(href + "/") || (href === "/servers" && path.startsWith("/containers")) || (href === "/apm" && path.startsWith("/traces"));
    return hit && !allHrefs.some((h) => h !== href && h.startsWith(href + "/") && (path === h || path.startsWith(h + "/")));
  };

  return (
    <div className="min-h-screen md:grid md:grid-cols-[230px_minmax(0,1fr)]">
      <aside className={cx("bg-[#0a0e16] text-zinc-100 dark:border-r dark:border-zinc-800 md:sticky md:top-0 md:flex md:h-screen md:flex-col md:p-3", menu ? "block p-3" : "hidden")}>
        <div className="hidden px-2 pb-4 pt-1 md:block"><Logo dark /></div>
        <nav aria-label="Main" className="grid gap-3 overflow-y-auto">
          {nav.map((g, gi) => (
            <div key={gi} className="grid gap-0.5">
              {g.group && <div className="px-3 pb-0.5 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">{g.group}</div>}
              {g.items.map((n) => {
                const on = active(n.href);
                return <Link key={n.href} href={n.href} aria-current={on ? "page" : undefined} className={cx("rounded-lg px-3 py-2 text-sm", on ? "bg-brand font-semibold text-white" : "text-zinc-200 hover:bg-white/10")}>{n.label}</Link>;
              })}
            </div>
          ))}
        </nav>
        <div className="mt-auto pt-4">
          {me.organizations.length > 1 ? (
            <label className="block px-2 text-xs text-zinc-400">Organization
              <select value={org.id} onChange={async (e) => { await api(`/organizations/${e.target.value}/switch`, { method: "POST" }); await reload(); router.push("/dashboard"); }} className="mt-1 w-full rounded-md border border-white/20 bg-transparent px-2 py-2 text-sm text-white">
                {me.organizations.map((o) => <option key={o.id} value={o.id} className="text-ink">{o.name}</option>)}
              </select>
            </label>
          ) : (
            <div className="px-2 text-sm"><div className="font-semibold">{org.name}</div></div>
          )}
          <div className="px-2 pt-1 text-xs capitalize text-zinc-400">{org.role}</div>
        </div>
      </aside>
      <div className="min-w-0">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-2 border-b border-zinc-200 bg-white/90 px-4 backdrop-blur dark:border-zinc-800 dark:bg-zinc-950/90">
          <div className="flex items-center gap-2">
            <button className="rounded-lg p-2 md:hidden" aria-label="Toggle menu" aria-expanded={menu} onClick={() => setMenu(!menu)}>
              <svg width="22" height="22" viewBox="0 0 24 24" stroke="currentColor" strokeWidth="2" aria-hidden><path d="M3 6h18M3 12h18M3 18h18" /></svg>
            </button>
            <span className="md:hidden"><Logo /></span>
          </div>
          <div className="flex items-center gap-1">
            <TimePicker className="mr-1 hidden lg:flex" />
            <ThemeToggle />
            <Bell />
            <Link href="/profile" className="hidden max-w-[40vw] truncate sm:block rounded-lg px-2 py-2 text-sm hover:bg-zinc-100 dark:hover:bg-zinc-800">{me.user.name || me.user.email}</Link>
            <button className="rounded-lg px-2 py-2 text-sm text-zinc-500 hover:bg-zinc-100 dark:hover:bg-zinc-800" onClick={async () => { await api("/auth/logout", { method: "POST" }).catch(() => {}); window.location.href = "/signin"; }}>Sign out</button>
          </div>
        </header>
        {!me.user.email_verified && me.email_configured && (
          <div className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200">
            Please verify your email address. <button className="font-semibold underline" onClick={() => api("/auth/resend-verification", { method: "POST" })}>Resend link</button>
          </div>
        )}
        <div className="border-b border-zinc-200 px-4 py-2 lg:hidden dark:border-zinc-800"><TimePicker className="w-fit" /></div>
        <main className="mx-auto max-w-[1320px] px-4 py-6 md:px-6">{children}</main>
      </div>
    </div>
  );
}
