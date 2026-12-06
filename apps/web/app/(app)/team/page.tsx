"use client";

import { useState } from "react";
import { Button, Card, Confirm, ErrorBox, Field, Input, Notice, PageHeader, Select, Spinner, Table, Pill } from "@/components/ui";
import { useSession } from "@/components/session";
import { api } from "@/lib/api";
import { dt } from "@/lib/format";
import { useApi } from "@/lib/hooks";

const ROLE_HELP = "Owner: everything including billing. Admin: servers, members, alerts and settings. Operator: view everything and acknowledge alerts. Viewer: read-only.";

export default function Team() {
  const { me, can, tz, reload: reloadMe } = useSession();
  const { data, error, loading, reload } = useApi<any>("/organizations/current/members");
  const [err, setErr] = useState<unknown>(null);
  const [invite, setInvite] = useState<any>(null);
  const [remove, setRemove] = useState<any>(null);
  const [transfer, setTransfer] = useState<any>(null);
  const act = async (fn: () => Promise<any>) => { setErr(null); try { await fn(); reload(); } catch (e) { setErr(e); } };
  if (loading) return <Spinner />;
  if (error) return <ErrorBox error={error} retry={reload} />;
  return (
    <>
      <PageHeader title="Team" subtitle={ROLE_HELP} />
      <ErrorBox error={err} />
      <Card className="mb-4" title="Members">
        <Table head={["Member", "Role", "2FA", "Joined", ""]}>
          {data.members.map((m: any) => (
            <tr key={m.id}>
              <td><div className="font-medium">{m.name || m.email}</div><div className="text-xs text-zinc-500">{m.email}</div></td>
              <td>{can("admin") && m.role !== "owner" && m.user_id !== me?.user.id ? (
                <Select aria-label={`Role for ${m.email}`} value={m.role} onChange={(e) => act(() => api(`/organizations/current/members/${m.id}`, { method: "PATCH", body: { role: e.target.value } }))} className="max-w-40">
                  <option value="admin">Admin</option><option value="operator">Operator</option><option value="viewer">Viewer</option>
                </Select>
              ) : <span className="capitalize">{m.role}</span>}</td>
              <td>{m.mfa_enabled ? <Pill tone="green">On</Pill> : <Pill tone="amber">Off</Pill>}</td>
              <td className="whitespace-nowrap text-zinc-500">{dt(m.joined_at, tz, { timeStyle: undefined })}</td>
              <td className="whitespace-nowrap">
                {can("owner") && m.role !== "owner" && <Button variant="ghost" onClick={() => setTransfer(m)}>Make owner</Button>}
                {can("admin") && m.role !== "owner" && m.user_id !== me?.user.id && <Button variant="ghost" onClick={() => setRemove(m)}>Remove</Button>}
              </td>
            </tr>
          ))}
        </Table>
      </Card>
      {can("admin") && (
        <Card title="Invite a member">
          <form className="flex flex-wrap items-end gap-3" onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            setErr(null);
            try {
              setInvite(await api("/organizations/current/invitations", { method: "POST", body: { email: f.get("email"), role: f.get("role") } }));
              (e.target as HTMLFormElement).reset();
              reload();
            } catch (x) { setErr(x); }
          }}>
            <div className="min-w-64 flex-1"><Field label="Email"><Input id="inv-email" name="email" type="email" required /></Field></div>
            <Field label="Role"><Select id="inv-role" name="role" defaultValue="operator"><option value="admin">Admin</option><option value="operator">Operator</option><option value="viewer">Viewer</option></Select></Field>
            <Button type="submit">Send invitation</Button>
          </form>
          {invite && (
            <Notice>{invite.email_sent ? `Invitation emailed to ${invite.email}.` : "Email is not configured, so share this one-time link with the person directly:"}
              <code className="mt-1 block break-all">{invite.invite_link}</code><span className="text-xs">Expires {dt(invite.expires_at, tz)}.</span>
            </Notice>
          )}
          {data.invitations?.length > 0 && (
            <div className="mt-4">
              <h3 className="mb-2 text-sm font-semibold">Pending invitations</h3>
              <Table head={["Email", "Role", "Expires", ""]}>
                {data.invitations.map((i: any) => <tr key={i.id}><td>{i.email}</td><td className="capitalize">{i.role}</td><td>{dt(i.expires_at, tz)}</td><td><Button variant="ghost" onClick={() => act(() => api(`/organizations/current/invitations/${i.id}`, { method: "DELETE" }))}>Revoke</Button></td></tr>)}
              </Table>
            </div>
          )}
        </Card>
      )}
      <Confirm open={!!remove} title="Remove member?" body={`${remove?.email} will lose access to this organization immediately.`} confirmLabel="Remove" onClose={() => setRemove(null)} onConfirm={async () => { await api(`/organizations/current/members/${remove.id}`, { method: "DELETE" }); reload(); }} />
      <Confirm open={!!transfer} title="Transfer ownership?" body={`${transfer?.email} becomes the owner (billing and all settings). You become an admin.`} confirmLabel="Transfer" onClose={() => setTransfer(null)} onConfirm={async () => { await api(`/organizations/current/transfer-ownership/${transfer.id}`, { method: "POST" }); await reloadMe(); reload(); }} />
    </>
  );
}
