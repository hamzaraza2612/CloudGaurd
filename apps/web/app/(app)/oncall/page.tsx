"use client";

import { useState } from "react";
import { ArrowDown, ArrowUp, Clock, PhoneCall, Plus, Trash2, UserRound } from "lucide-react";
import { useSession } from "@/components/session";
import { Button, Card, Confirm, Empty, ErrorBox, Field, Input, Notice, PageHeader, Pill, Select, Spinner, cx } from "@/components/ui";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const ZONES = typeof Intl !== "undefined" && "supportedValuesOf" in Intl ? (Intl as any).supportedValuesOf("timeZone") as string[] : ["UTC"];
const localZone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch { return "UTC"; } };

type Person = { id: string; name: string; email: string; has_phone: boolean };
type Schedule = any;
type Policy = any;

function Avatar({ name }: { name: string }) {
  const i = name.replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean).map((p) => p[0]).slice(0, 2).join("").toUpperCase() || "?";
  return <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-brand to-teal-600 text-xs font-bold text-white">{i}</span>;
}

function ScheduleForm({ initial, members, onSaved, onCancel }: { initial?: Schedule; members: Person[]; onSaved: () => void; onCancel: () => void }) {
  const [people, setPeople] = useState<string[]>(initial?.participants?.map((p: Person) => p.id) || []);
  const [rotation, setRotation] = useState<string>(initial?.rotation || "weekly");
  const [overrides, setOverrides] = useState<{ user_id: string; starts_at: string; ends_at: string }[]>(
    (initial?.overrides || []).map((o: any) => ({ user_id: o.user_id, starts_at: o.starts_at.slice(0, 16), ends_at: o.ends_at.slice(0, 16) })));
  const [err, setErr] = useState<unknown>(null);
  const move = (i: number, d: number) => { const n = [...people]; [n[i], n[i + d]] = [n[i + d], n[i]]; setPeople(n); };
  const name = (id: string) => members.find((m) => m.id === id)?.name || "(removed)";
  return (
    <form className="grid gap-4" onSubmit={async (e) => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      const iso = (v: string) => new Date(v).toISOString();
      const body = { name: f.get("name"), timezone: f.get("tz"), rotation, handoff_time: f.get("time"), handoff_weekday: Number(f.get("weekday") || 0),
        anchor_date: f.get("anchor") || undefined, participants: people,
        overrides: overrides.filter((o) => o.user_id && o.starts_at && o.ends_at).map((o) => ({ user_id: o.user_id, starts_at: iso(o.starts_at), ends_at: iso(o.ends_at) })) };
      setErr(null);
      try { await api(initial ? `/oncall/schedules/${initial.id}` : "/oncall/schedules", { method: initial ? "PUT" : "POST", body }); onSaved(); } catch (x) { setErr(x); }
    }}>
      <ErrorBox error={err} />
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Name"><Input name="name" required maxLength={120} defaultValue={initial?.name || "Primary on-call"} /></Field>
        <Field label="Time zone"><Select name="tz" defaultValue={initial?.timezone || localZone()}>{["UTC", ...ZONES.filter((z) => z !== "UTC")].map((z) => <option key={z}>{z}</option>)}</Select></Field>
        <Field label="Rotation"><Select value={rotation} onChange={(e) => setRotation(e.target.value)}><option value="weekly">Weekly</option><option value="daily">Daily</option></Select></Field>
        {rotation === "weekly" && <Field label="Hand over on"><Select name="weekday" defaultValue={String(initial?.handoff_weekday ?? 0)}>{DAYS.map((d, i) => <option key={d} value={i}>{d}</option>)}</Select></Field>}
        <Field label="Hand over at"><Input name="time" type="time" required defaultValue={initial?.handoff_time || "09:00"} /></Field>
        <Field label="Rotation starts" hint="The first person's first shift starts at the first handover on or after this date."><Input name="anchor" type="date" defaultValue={initial?.anchor_date || new Date().toISOString().slice(0, 10)} /></Field>
      </div>
      <div>
        <div className="mb-1.5 text-sm font-medium">People, in order</div>
        <ol className="grid gap-1.5">
          {people.map((p, i) => (
            <li key={p + i} className="flex items-center gap-2 rounded-lg border border-zinc-200 px-2 py-1.5 dark:border-zinc-800">
              <span className="w-5 text-center text-xs text-zinc-500">{i + 1}</span><Avatar name={name(p)} /><span className="flex-1 text-sm">{name(p)}</span>
              {!members.find((m) => m.id === p)?.has_phone && <Pill tone="amber">no phone</Pill>}
              <button type="button" aria-label="Move up" disabled={i === 0} onClick={() => move(i, -1)} className="p-1 text-zinc-500 disabled:opacity-30"><ArrowUp size={14} /></button>
              <button type="button" aria-label="Move down" disabled={i === people.length - 1} onClick={() => move(i, 1)} className="p-1 text-zinc-500 disabled:opacity-30"><ArrowDown size={14} /></button>
              <button type="button" aria-label="Remove" onClick={() => setPeople(people.filter((_, j) => j !== i))} className="p-1 text-zinc-500 hover:text-red-600"><Trash2 size={14} /></button>
            </li>
          ))}
        </ol>
        <Select aria-label="Add person" className="mt-2 max-w-xs" value="" onChange={(e) => e.target.value && setPeople([...people, e.target.value])}>
          <option value="">+ Add a person…</option>
          {members.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
        </Select>
      </div>
      <div>
        <div className="mb-1.5 text-sm font-medium">Overrides <span className="font-normal text-zinc-500">(cover for someone: holidays, sick days)</span></div>
        {overrides.map((o, i) => (
          <div key={i} className="mb-1.5 grid gap-2 sm:grid-cols-[1fr_1fr_1fr_auto]">
            <Select aria-label="Person" value={o.user_id} onChange={(e) => setOverrides(overrides.map((x, j) => j === i ? { ...x, user_id: e.target.value } : x))}>
              <option value="">Who covers…</option>{members.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
            </Select>
            <Input aria-label="From" type="datetime-local" value={o.starts_at} onChange={(e) => setOverrides(overrides.map((x, j) => j === i ? { ...x, starts_at: e.target.value } : x))} />
            <Input aria-label="Until" type="datetime-local" value={o.ends_at} onChange={(e) => setOverrides(overrides.map((x, j) => j === i ? { ...x, ends_at: e.target.value } : x))} />
            <Button type="button" variant="ghost" onClick={() => setOverrides(overrides.filter((_, j) => j !== i))}>Remove</Button>
          </div>
        ))}
        <Button type="button" variant="secondary" onClick={() => setOverrides([...overrides, { user_id: "", starts_at: "", ends_at: "" }])}>Add override</Button>
      </div>
      <div className="flex gap-2"><Button type="submit">{initial ? "Save schedule" : "Create schedule"}</Button><Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button></div>
    </form>
  );
}

type Step = { delay_minutes: number; targets: { type: "user" | "schedule" | "channel"; id: string }[] };

function PolicyForm({ initial, members, schedules, channels, onSaved, onCancel }: {
  initial?: Policy; members: Person[]; schedules: Schedule[]; channels: any[]; onSaved: () => void; onCancel: () => void;
}) {
  const [steps, setSteps] = useState<Step[]>(initial?.steps?.map((s: any) => ({ delay_minutes: s.delay_minutes, targets: s.targets.map((t: any) => ({ type: t.type, id: t.id })) }))
    || [{ delay_minutes: 0, targets: schedules[0] ? [{ type: "schedule", id: schedules[0].id }] : [] }, { delay_minutes: 15, targets: [] }]);
  const [err, setErr] = useState<unknown>(null);
  const options = [
    ...schedules.map((s) => ({ v: `schedule:${s.id}`, l: `On call in “${s.name}”` })),
    ...members.map((m) => ({ v: `user:${m.id}`, l: m.name })),
    ...channels.map((c) => ({ v: `channel:${c.id}`, l: `Channel: ${c.name}` })),
  ];
  const label = (t: { type: string; id: string }) => options.find((o) => o.v === `${t.type}:${t.id}`)?.l || "(deleted)";
  const set = (i: number, p: Partial<Step>) => setSteps(steps.map((s, j) => (j === i ? { ...s, ...p } : s)));
  return (
    <form className="grid gap-4" onSubmit={async (e) => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      const body = { name: f.get("name"), repeat: Number(f.get("repeat")), min_severity: f.get("sev"), is_default: f.get("default") === "on", steps };
      setErr(null);
      try { await api(initial ? `/oncall/policies/${initial.id}` : "/oncall/policies", { method: initial ? "PUT" : "POST", body }); onSaved(); } catch (x) { setErr(x); }
    }}>
      <ErrorBox error={err} />
      <div className="grid gap-3 md:grid-cols-3">
        <Field label="Name"><Input name="name" required maxLength={120} defaultValue={initial?.name || "Default escalation"} /></Field>
        <Field label="Page for"><Select name="sev" defaultValue={initial?.min_severity || "critical"}><option value="critical">Critical alerts</option><option value="warning">Warning and critical</option><option value="info">All alerts</option></Select></Field>
        <Field label="If nobody acknowledges"><Select name="repeat" defaultValue={String(initial?.repeat ?? 1)}><option value="0">Stop after the last step</option><option value="1">Repeat once</option><option value="2">Repeat twice</option><option value="5">Repeat 5 times</option></Select></Field>
      </div>
      <ol className="grid gap-2">
        {steps.map((s, i) => (
          <li key={i} className="rounded-xl border border-zinc-200 p-3 dark:border-zinc-800">
            <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-brand text-xs font-bold text-white">{i + 1}</span>
              {i === 0 ? "Right away, or after" : "If still not acknowledged after"}
              <Input aria-label="Minutes" type="number" min={0} max={1440} value={s.delay_minutes} onChange={(e) => set(i, { delay_minutes: Number(e.target.value) })} className="min-h-8 w-20 text-sm" />
              minutes, page:
              <button type="button" className="ml-auto p-1 text-zinc-500 hover:text-red-600" aria-label="Remove step" disabled={steps.length === 1} onClick={() => setSteps(steps.filter((_, j) => j !== i))}><Trash2 size={14} /></button>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {s.targets.map((t, k) => (
                <span key={k} className="inline-flex items-center gap-1 rounded-full bg-zinc-100 py-1 pl-2.5 pr-1 text-xs dark:bg-zinc-800">{label(t)}
                  <button type="button" aria-label="Remove" onClick={() => set(i, { targets: s.targets.filter((_, j) => j !== k) })} className="rounded-full px-1 hover:bg-zinc-200 dark:hover:bg-zinc-700">×</button></span>
              ))}
              <Select aria-label="Add target" className="!min-h-8 !w-auto text-xs" value="" onChange={(e) => {
                const [type, id] = e.target.value.split(":");
                if (id && !s.targets.some((t) => t.type === type && t.id === id)) set(i, { targets: [...s.targets, { type: type as any, id }] });
              }}>
                <option value="">+ Add who to page…</option>{options.map((o) => <option key={o.v} value={o.v}>{o.l}</option>)}
              </Select>
            </div>
          </li>
        ))}
      </ol>
      <div><Button type="button" variant="secondary" disabled={steps.length >= 10} onClick={() => setSteps([...steps, { delay_minutes: 15, targets: [] }])}><Plus size={14} />Add step</Button></div>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="default" defaultChecked={initial?.is_default ?? true} className="h-4 w-4" />Use for every alert rule that has no policy of its own</label>
      <div className="flex gap-2"><Button type="submit">{initial ? "Save policy" : "Create policy"}</Button><Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button></div>
    </form>
  );
}

export default function OnCall() {
  const { can, tz } = useSession();
  const sch = useApi<any>("/oncall/schedules", 60000);
  const pol = useApi<any>("/oncall/policies");
  const mem = useApi<any>("/organizations/current/members");
  const chans = useApi<any>(can("admin") ? "/notification-channels" : null);
  const [editS, setEditS] = useState<Schedule | "new" | null>(null);
  const [editP, setEditP] = useState<Policy | "new" | null>(null);
  const [del, setDel] = useState<{ kind: "schedules" | "policies"; item: any } | null>(null);
  const admin = can("admin");
  if (sch.loading || pol.loading || mem.loading) return <Spinner />;
  const err = sch.error || pol.error || mem.error;
  if (err) return <ErrorBox error={err} retry={() => { sch.reload(); pol.reload(); mem.reload(); }} />;
  const members: Person[] = (mem.data.members || []).map((m: any) => ({ id: m.user_id, name: m.name || m.email, email: m.email, has_phone: m.has_phone }));
  const schedules: Schedule[] = sch.data.items;
  const policies: Policy[] = pol.data.items;
  const fmt = (iso: string) => dt(iso, tz, { dateStyle: "medium", timeStyle: "short" });
  return (
    <>
      <PageHeader title="On-call" subtitle="Who gets paged, in what order, until someone acknowledges the alert."
        actions={admin && <><Button variant="secondary" onClick={() => setEditS("new")}>New schedule</Button><Button onClick={() => setEditP("new")}>New escalation policy</Button></>} />
      {!admin && <Notice tone="amber">Only admins can change schedules and escalation policies.</Notice>}

      {schedules.length > 0 && (
        <div className="mb-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {schedules.map((s) => (
            <div key={s.id} className="flex items-center gap-3 rounded-xl border border-zinc-200/80 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900/70">
              <span className="flex h-10 w-10 items-center justify-center rounded-full bg-emerald-50 text-brand dark:bg-emerald-950/50"><PhoneCall size={18} aria-hidden /></span>
              <div className="min-w-0">
                <div className="text-xs text-zinc-500">On call now · {s.name}</div>
                <div className="truncate font-semibold">{s.on_call_now?.name || "Nobody"}</div>
                {s.upcoming?.[0] && <div className="text-xs text-zinc-500">until {fmt(s.upcoming[0].ends_at)}</div>}
              </div>
            </div>
          ))}
        </div>
      )}

      {editS && <Card className="mb-4" title={editS === "new" ? "New schedule" : `Edit ${editS.name}`}>
        <ScheduleForm initial={editS === "new" ? undefined : editS} members={members} onCancel={() => setEditS(null)} onSaved={() => { setEditS(null); sch.reload(); pol.reload(); }} />
      </Card>}
      {editP && <Card className="mb-4" title={editP === "new" ? "New escalation policy" : `Edit ${editP.name}`}>
        <PolicyForm initial={editP === "new" ? undefined : editP} members={members} schedules={schedules} channels={chans.data?.items || []}
          onCancel={() => setEditP(null)} onSaved={() => { setEditP(null); pol.reload(); }} />
      </Card>}

      <div className="grid gap-4 xl:grid-cols-2">
        <Card title="Schedules">
          {schedules.length === 0 ? (
            <Empty title="No schedules yet" action={admin ? <Button onClick={() => setEditS("new")}>Create a schedule</Button> : undefined}>A schedule rotates the pager between people every day or week, with overrides for holidays.</Empty>
          ) : (
            <ul className="grid gap-4">
              {schedules.map((s) => (
                <li key={s.id} className="rounded-lg border border-zinc-100 p-3 dark:border-zinc-800">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div><div className="font-semibold">{s.name}</div><div className="text-xs text-zinc-500">
                      {s.rotation === "weekly" ? `Weekly, ${DAYS[s.handoff_weekday]}` : "Daily"} at {s.handoff_time} · {s.timezone} · {s.participants.length} people</div></div>
                    {admin && <div className="flex gap-1"><Button variant="ghost" className="min-h-8" onClick={() => setEditS(s)}>Edit</Button><Button variant="ghost" className="min-h-8" onClick={() => setDel({ kind: "schedules", item: s })}>Delete</Button></div>}
                  </div>
                  <ol className="mt-3 grid gap-1">
                    {(s.upcoming || []).slice(0, 4).map((u: any, i: number) => (
                      <li key={i} className={cx("flex items-center gap-2 rounded-md px-2 py-1.5 text-sm", i === 0 && "bg-emerald-50/70 dark:bg-emerald-950/30")}>
                        <UserRound size={14} className="text-zinc-500" aria-hidden /><span className="flex-1 font-medium">{u.user?.name || "—"}</span>
                        <span className="text-xs text-zinc-500"><Clock size={12} className="mr-1 inline" aria-hidden />{fmt(u.starts_at)} → {fmt(u.ends_at)}</span>
                      </li>
                    ))}
                  </ol>
                  {s.overrides?.length > 0 && <div className="mt-2 text-xs text-zinc-500">Overrides: {s.overrides.map((o: any) => `${o.user?.name || "?"} ${fmt(o.starts_at)} → ${fmt(o.ends_at)}`).join(" · ")}</div>}
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card title="Escalation policies">
          {policies.length === 0 ? (
            <Empty title="No escalation policy" action={admin ? <Button onClick={() => setEditP("new")}>Create a policy</Button> : undefined}>
              Without a policy alerts only go to channels and email. A policy pages the on-call person (app, email and SMS) and moves to the next person if nobody acknowledges.
            </Empty>
          ) : (
            <ul className="grid gap-4">
              {policies.map((p) => (
                <li key={p.id} className="rounded-lg border border-zinc-100 p-3 dark:border-zinc-800">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2"><span className="font-semibold">{p.name}</span>{p.is_default && <Pill tone="green">Default</Pill>}
                      <Pill>{p.min_severity === "critical" ? "critical" : p.min_severity === "warning" ? "warning+" : "all"}</Pill></div>
                    {admin && <div className="flex gap-1"><Button variant="ghost" className="min-h-8" onClick={() => setEditP(p)}>Edit</Button><Button variant="ghost" className="min-h-8" onClick={() => setDel({ kind: "policies", item: p })}>Delete</Button></div>}
                  </div>
                  <ol className="relative mt-3 grid gap-2 before:absolute before:bottom-3 before:left-[11px] before:top-3 before:w-px before:bg-zinc-200 dark:before:bg-zinc-700">
                    {p.steps.map((s: any, i: number) => (
                      <li key={i} className="relative flex gap-3 text-sm">
                        <span className="z-10 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-zinc-900 text-[11px] font-bold text-white dark:bg-zinc-700">{i + 1}</span>
                        <span><span className="text-zinc-500">{i === 0 ? (s.delay_minutes ? `After ${s.delay_minutes} min` : "Immediately") : `+${s.delay_minutes} min if unacknowledged`}: </span>
                          {s.targets.map((t: any) => t.type === "schedule" ? `on call in ${t.name}` : t.name).join(", ")}</span>
                      </li>
                    ))}
                  </ol>
                  <div className="mt-2 text-xs text-zinc-500">{p.repeat ? `Repeats ${p.repeat}× if nobody acknowledges.` : "Stops after the last step."}</div>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>
      <p className="mt-4 text-xs text-zinc-500">People are paged in the app, by email, and by SMS when they have a mobile number in their profile and an SMS channel is set up. Acknowledging an alert stops the paging; snoozing pauses it.</p>
      <Confirm open={!!del} title={`Delete ${del?.item?.name}?`} body={del?.kind === "policies" ? "Alerts that use it stop escalating." : "Policies that page this schedule will skip it."}
        confirmLabel="Delete" onClose={() => setDel(null)} onConfirm={async () => { await api(`/oncall/${del!.kind}/${del!.item.id}`, { method: "DELETE" }); sch.reload(); pol.reload(); }} />
    </>
  );
}
