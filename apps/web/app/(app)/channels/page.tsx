"use client";

import { useState } from "react";
import { Button, Card, Confirm, Empty, ErrorBox, Field, Input, Notice, PageHeader, Pill, Select, Spinner, Table } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { ago } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const KINDS: Record<string, { label: string; fields: [string, string, string?, boolean?][]; help: string }> = {
  email: { label: "Email", fields: [["to", "Send to", "ops@yourcompany.com, noc@yourcompany.com"]], help: "Sends through the server's SMTP settings (CG_SMTP_HOST). Use a team mailbox or distribution list." },
  sms: { label: "SMS (Twilio)", fields: [["account_sid", "Account SID", "AC…"], ["auth_token", "Auth token", "", true], ["from_number", "From number", "+15550001234"], ["to", "Send to", "+923001234567, +923331234567"]],
    help: "Uses your Twilio account (twilio.com → Console → Account SID and Auth token, plus a Twilio phone number). On-call paging also texts people through this account." },
  slack: { label: "Slack", fields: [["url", "Incoming webhook URL", "https://hooks.slack.com/services/…", true]], help: "In Slack: Apps → Incoming Webhooks → Add to a channel, then paste the URL." },
  telegram: { label: "Telegram", fields: [["bot_token", "Bot token", "123456:ABC…", true], ["chat_id", "Chat ID", "-1001234567890"]], help: "Create a bot with @BotFather, add it to your group, and use the group's chat id." },
  whatsapp: { label: "WhatsApp (Meta Cloud API)", fields: [["access_token", "Access token", "EAAG…", true], ["phone_number_id", "Phone number ID", "1234567890"], ["to", "Send to", "+923001234567, +923331234567"], ["template", "Template name (optional)", "cloudguard_alert"], ["language", "Template language (optional)", "en"]],
    help: "Uses the WhatsApp Business Cloud API. Messages to people who have not messaged you in 24 hours need an approved template with one body parameter." },
  webhook: { label: "Webhook", fields: [["url", "URL", "https://example.com/hooks/cloudguard"], ["secret", "Signing secret (optional)", "Generated if empty", true]], help: "CloudGuard POSTs JSON and signs it with HMAC-SHA256 in the x-cloudguard-signature header." },
};

export default function Channels() {
  const { can } = useSession();
  const ch = useApi<any>("/notification-channels");
  const [kind, setKind] = useState("email");
  const [err, setErr] = useState<unknown>(null);
  const [msg, setMsg] = useState("");
  const [del, setDel] = useState<any>(null);
  const [busy, setBusy] = useState("");
  const [edit, setEdit] = useState<any>(null);
  const admin = can("admin");
  return (
    <>
      <PageHeader title="Alert channels" subtitle="Where alerts are sent: email, SMS, Slack, Telegram, WhatsApp or your own webhook. Secrets are encrypted at rest." />
      <ErrorBox error={err} />
      {msg && <Notice>{msg}</Notice>}
      {!admin && <Notice tone="amber">Only admins can add or change alert channels.</Notice>}
      {ch.loading ? <Spinner /> : ch.error ? <ErrorBox error={ch.error} retry={ch.reload} /> : ch.data.items.length === 0 ? (
        <Empty title="No channels yet">Add a channel below. Every alert at or above the chosen severity is sent there, and again when it resolves.</Empty>
      ) : (
        <Card className="mb-4">
          <Table head={["Name", "Type", "Destination", "Severity", "Last delivery", "Enabled", ""]}>
            {ch.data.items.map((c: any) => (
              <tr key={c.id}>
                <td className="font-medium">{c.name}</td>
                <td>{KINDS[c.kind]?.label || c.kind}</td>
                <td className="max-w-[260px] truncate font-mono text-xs">{Object.entries(c.config).map(([k, v]) => `${k}: ${v}`).join(" · ")}</td>
                <td className="capitalize">{c.min_severity}+</td>
                <td>{c.last_error ? <Pill tone="red">Failed {ago(c.last_error_at)}</Pill> : c.last_sent_at ? <Pill tone="green">OK {ago(c.last_sent_at)}</Pill> : "—"}
                  {c.last_error && <div className="mt-1 max-w-[260px] text-xs text-red-600">{c.last_error}</div>}</td>
                <td><input type="checkbox" aria-label="Enabled" disabled={!admin} checked={c.enabled} onChange={async (e) => { try { await api(`/notification-channels/${c.id}`, { method: "PATCH", body: { enabled: e.target.checked } }); ch.reload(); } catch (x) { setErr(x); } }} className="h-4 w-4" /></td>
                <td className="whitespace-nowrap">{admin && <>
                  <Button variant="ghost" disabled={busy === c.id} onClick={async () => { setBusy(c.id); setErr(null); setMsg(""); try { await api(`/notification-channels/${c.id}/test`, { method: "POST" }); setMsg(`Test message sent to ${c.name}.`); } catch (x) { setErr(x); } finally { setBusy(""); ch.reload(); } }}>{busy === c.id ? "Sending…" : "Send test"}</Button>
                  <Button variant="ghost" onClick={() => setEdit(edit?.id === c.id ? null : c)}>Edit</Button>
                  <Button variant="ghost" onClick={() => setDel(c)}>Delete</Button></>}</td>
              </tr>
            ))}
          </Table>
        </Card>
      )}
      {admin && edit && (
        <Card className="mb-4" title={`Edit ${edit.name}`}>
          <form key={edit.id} className="grid gap-3 md:grid-cols-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const config: Record<string, string> = {};
            for (const [k] of KINDS[edit.kind]?.fields || []) config[k] = String(f.get(k) || "").trim();
            setErr(null); setMsg("");
            try {
              await api(`/notification-channels/${edit.id}`, { method: "PATCH", body: { name: f.get("name"), config, min_severity: f.get("sev"), notify_resolved: f.get("resolved") === "on" } });
              setMsg("Channel saved."); setEdit(null); ch.reload();
            } catch (x) { setErr(x); }
          }}>
            <Field label="Name"><Input name="name" required maxLength={120} defaultValue={edit.name} /></Field>
            <Field label="Minimum severity"><Select name="sev" defaultValue={edit.min_severity}><option value="info">Info and above</option><option value="warning">Warning and above</option><option value="critical">Critical only</option></Select></Field>
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="resolved" defaultChecked={edit.notify_resolved} className="h-4 w-4" /> Also send when resolved</label>
            {(KINDS[edit.kind]?.fields || []).map(([k, label, ph, flagged]) => {
              // the API masks secret values; a masked value must never be sent back
              const secret = flagged || /…|••••/.test(String(edit.config?.[k] ?? ""));
              return (
              <Field key={k} label={label} hint={secret ? "Leave empty to keep the saved value." : undefined}>
                <Input name={k} type={secret ? "password" : "text"} autoComplete="off" placeholder={secret ? "unchanged" : ph} defaultValue={secret ? "" : String(edit.config?.[k] ?? "")} />
              </Field>
              );
            })}
            <div className="flex gap-2 md:col-span-3"><Button type="submit">Save</Button><Button type="button" variant="ghost" onClick={() => setEdit(null)}>Cancel</Button></div>
          </form>
        </Card>
      )}
      {admin && (
        <Card title="Add channel">
          <form className="grid gap-3 md:grid-cols-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const config: Record<string, string> = {};
            for (const [k] of KINDS[kind].fields) { const v = String(f.get(k) || "").trim(); if (v) config[k] = v; }
            setErr(null); setMsg("");
            try {
              const r = await api("/notification-channels", { method: "POST", body: { name: f.get("name"), kind, config, min_severity: f.get("sev"), notify_resolved: f.get("resolved") === "on" } });
              setMsg(r.signing_secret ? `Channel added. Signing secret (shown once): ${r.signing_secret}` : "Channel added. Use “Send test” to check delivery.");
              (e.target as HTMLFormElement).reset();
              ch.reload();
            } catch (x) { setErr(x); }
          }}>
            <Field label="Type"><Select value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</Select></Field>
            <Field label="Name"><Input name="name" required maxLength={120} placeholder="On-call" /></Field>
            <Field label="Minimum severity"><Select name="sev" defaultValue="warning"><option value="info">Info and above</option><option value="warning">Warning and above</option><option value="critical">Critical only</option></Select></Field>
            {KINDS[kind].fields.map(([k, label, ph, secret]) => <Field key={kind + k} label={label}><Input name={k} type={secret ? "password" : "text"} autoComplete="off" placeholder={ph} required={!label.includes("optional")} /></Field>)}
            <label className="flex items-center gap-2 text-sm"><input type="checkbox" name="resolved" defaultChecked className="h-4 w-4" /> Also send when resolved</label>
            <p className="text-sm text-zinc-500 md:col-span-3">{KINDS[kind].help}</p>
            <div className="md:col-span-3"><Button type="submit">Add channel</Button></div>
          </form>
        </Card>
      )}
      <Confirm open={!!del} title="Delete channel?" body={`Alerts will no longer be sent to "${del?.name}".`} confirmLabel="Delete" onClose={() => setDel(null)} onConfirm={async () => { await api(`/notification-channels/${del.id}`, { method: "DELETE" }); ch.reload(); }} />
    </>
  );
}
