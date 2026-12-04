"use client";

import { useState } from "react";
import { Button, Field, Input, Select } from "./ui";

type Step = { name: string; method: string; url: string; headers: string; body: string; expect_status: string; expect_text: string; extract: string };
const blankStep = (): Step => ({ name: "", method: "GET", url: "", headers: "", body: "", expect_status: "200-399", expect_text: "", extract: "" });

/** "Key: value" lines <-> object (headers), "var = json:path" lines <-> object (extract). */
const toLines = (o: Record<string, string> | undefined, sep: string) => Object.entries(o || {}).map(([k, v]) => `${k}${sep}${v}`).join("\n");
function fromLines(s: string, sep: string): Record<string, string> {
  const out: Record<string, string> = {};
  s.split("\n").map((l) => l.trim()).filter(Boolean).forEach((l) => {
    const i = l.indexOf(sep.trim());
    if (i > 0) out[l.slice(0, i).trim()] = l.slice(i + sep.trim().length).trim();
  });
  return out;
}

function stepIn(s: any): Step {
  return { name: s.name || "", method: s.method || "GET", url: s.url || "", headers: toLines(s.headers, ": "), body: s.body || "", expect_status: s.expect_status || "200-399",
    expect_text: s.expect_text || "", extract: toLines(s.extract, " = ") };
}
function stepOut(s: Step) {
  return { name: s.name || null, method: s.method, url: s.url.trim(), headers: fromLines(s.headers, ":"), body: s.body || null, expect_status: s.expect_status || "200-399",
    expect_text: s.expect_text || null, extract: fromLines(s.extract, "=") };
}

const area = "w-full rounded-lg border border-zinc-300 bg-white p-2 font-mono text-xs dark:border-zinc-700 dark:bg-zinc-950";

function Steps({ steps, set }: { steps: Step[]; set: (s: Step[]) => void }) {
  const up = (i: number, p: Partial<Step>) => set(steps.map((s, j) => (j === i ? { ...s, ...p } : s)));
  return (
    <div className="grid gap-3 md:col-span-3">
      <p className="text-xs text-zinc-500">Steps run in order and share variables. Pull a value out of a response with <code>name = json:data.token</code>, <code>regex:id=(\d+)</code> or <code>header:Location</code>, then use it later as <code>{"{{name}}"}</code> in a URL path, header or body.</p>
      {steps.map((s, i) => (
        <fieldset key={i} className="grid gap-2 rounded-lg border border-zinc-200 p-3 dark:border-zinc-800 md:grid-cols-[8rem_minmax(0,1fr)_10rem]">
          <legend className="px-1 text-xs font-semibold">Step {i + 1}</legend>
          <Select aria-label="Method" value={s.method} onChange={(e) => up(i, { method: e.target.value })}>{["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"].map((m) => <option key={m}>{m}</option>)}</Select>
          <Input aria-label="URL" required value={s.url} onChange={(e) => up(i, { url: e.target.value })} placeholder="https://api.example.com/login" />
          <Input aria-label="Expected status" value={s.expect_status} onChange={(e) => up(i, { expect_status: e.target.value })} placeholder="200-399" />
          <textarea aria-label="Headers" className={area} rows={2} value={s.headers} onChange={(e) => up(i, { headers: e.target.value })} placeholder={"Headers, one per line\nAuthorization: Bearer {{token}}"} />
          <textarea aria-label="Body" className={area} rows={2} value={s.body} onChange={(e) => up(i, { body: e.target.value })} placeholder='Body (optional) {"user":"probe"}' />
          <textarea aria-label="Extract" className={area} rows={2} value={s.extract} onChange={(e) => up(i, { extract: e.target.value })} placeholder={"Save values\ntoken = json:access_token"} />
          <Input aria-label="Must contain" value={s.expect_text} onChange={(e) => up(i, { expect_text: e.target.value })} placeholder="Response must contain (optional)" className="md:col-span-2" />
          <div className="flex gap-1">
            <Button type="button" variant="ghost" className="min-h-9 px-2" disabled={i === 0} onClick={() => { const n = [...steps]; [n[i - 1], n[i]] = [n[i], n[i - 1]]; set(n); }} aria-label="Move step up">↑</Button>
            <Button type="button" variant="ghost" className="min-h-9 px-2" disabled={steps.length === 1} onClick={() => set(steps.filter((_, j) => j !== i))}>Remove</Button>
          </div>
        </fieldset>
      ))}
      {steps.length < 10 && <div><Button type="button" variant="secondary" onClick={() => set([...steps, blankStep()])}>Add step</Button></div>}
    </div>
  );
}

/** Create or edit an uptime monitor (HTTP, TCP or multi-step API check). */
export function MonitorForm({ initial, onSubmit, submitLabel }: { initial?: any; onSubmit: (body: any) => Promise<void>; submitLabel: string }) {
  const editing = !!initial;
  const [kind, setKind] = useState<string>(initial?.kind || "http");
  const [steps, setSteps] = useState<Step[]>(initial?.steps?.length ? initial.steps.map(stepIn) : [blankStep()]);
  const [busy, setBusy] = useState(false);
  return (
    <form className="grid gap-3 md:grid-cols-3" onSubmit={async (e) => {
      e.preventDefault();
      const f = new FormData(e.currentTarget);
      const body: any = {
        name: f.get("name"), interval_seconds: Number(f.get("interval")), timeout_seconds: Number(f.get("timeout")), failure_threshold: Number(f.get("failures")),
        ssl_expiry_days: Number(f.get("ssl_days")), public: f.get("public") === "on",
      };
      if (!editing) body.kind = kind;
      if (kind === "multistep") {
        body.steps = steps.map(stepOut);
        body.target = body.steps[0].url;
      } else {
        body.target = f.get("target");
        if (kind === "http") { body.method = f.get("method"); body.expected_status = f.get("expected"); body.keyword = f.get("keyword") || null; }
      }
      setBusy(true);
      try { await onSubmit(body); } finally { setBusy(false); }
    }}>
      <Field label="Name"><Input name="name" required maxLength={120} placeholder="Website" defaultValue={initial?.name} /></Field>
      <Field label="Type">
        <Select value={kind} disabled={editing} onChange={(e) => setKind(e.target.value)}><option value="http">HTTP(S) URL</option><option value="tcp">TCP port</option><option value="multistep">Multi-step API check</option></Select>
      </Field>
      {kind !== "multistep" && <Field label={kind === "http" ? "URL" : "Host:port"}><Input name="target" required defaultValue={initial?.target} placeholder={kind === "http" ? "https://example.com/health" : "db.example.com:5432"} /></Field>}
      {kind === "http" && <>
        <Field label="Method"><Select name="method" defaultValue={initial?.method || "GET"}><option>GET</option><option>HEAD</option><option>POST</option></Select></Field>
        <Field label="Expected status" hint="e.g. 200-399, 200,301 or 2xx"><Input name="expected" defaultValue={initial?.expected_status || "200-399"} /></Field>
        <Field label="Must contain (optional)" hint="Text the page must include."><Input name="keyword" maxLength={200} defaultValue={initial?.keyword || ""} /></Field>
      </>}
      {kind === "multistep" && <Steps steps={steps} set={setSteps} />}
      <Field label="Check every"><Select name="interval" defaultValue={String(initial?.interval_seconds || 60)}><option value="30">30 seconds</option><option value="60">1 minute</option><option value="300">5 minutes</option><option value="900">15 minutes</option><option value="3600">1 hour</option></Select></Field>
      <Field label="Timeout (seconds)"><Input name="timeout" type="number" min={1} max={60} defaultValue={initial?.timeout_seconds || 10} /></Field>
      <Field label="Down after failed checks"><Input name="failures" type="number" min={1} max={10} defaultValue={initial?.failure_threshold || 2} /></Field>
      <Field label="Warn before TLS expiry (days)"><Input name="ssl_days" type="number" min={1} max={90} defaultValue={initial?.ssl_expiry_days || 14} /></Field>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="public" defaultChecked={initial?.public ?? true} className="h-4 w-4" /> Show on the public status page</label>
      <div className="md:col-span-3"><Button type="submit" disabled={busy}>{submitLabel}</Button></div>
    </form>
  );
}
