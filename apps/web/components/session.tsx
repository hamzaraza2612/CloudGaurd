"use client";

import { createContext, ReactNode, useCallback, useContext, useEffect, useState } from "react";
import { api } from "@/lib/api";

export type Role = "owner" | "admin" | "operator" | "viewer";
export type Me = {
  user: { id: string; email: string; name: string; timezone: string; email_verified: boolean; is_platform_admin: boolean; phone?: string | null; mfa_enabled?: boolean; recovery_codes_left?: number };
  organizations: { id: string; name: string; role: Role }[];
  active_organization: { id: string; name: string; role: Role } | null;
  email_configured: boolean;
  edition?: "saas" | "company";
  auth_method?: "password" | "mfa" | "sso";
  mfa_setup_required?: boolean;
};

const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2, owner: 3 };

type Ctx = { me: Me | null; reload: () => Promise<void>; can: (r: Role) => boolean; tz: string };
const SessionCtx = createContext<Ctx>({ me: null, reload: async () => {}, can: () => false, tz: "UTC" });

export function SessionProvider({ children, initial }: { children: ReactNode; initial?: Me | null }) {
  const [me, setMe] = useState<Me | null>(initial ?? null);
  const reload = useCallback(async () => setMe(await api<Me>("/me")), []);
  useEffect(() => {
    if (!initial) reload().catch(() => {});
  }, [initial, reload]);
  const role = me?.active_organization?.role;
  const can = (r: Role) => !!role && RANK[role] >= RANK[r];
  const tz = me?.user.timezone && me.user.timezone !== "UTC" ? me.user.timezone : Intl.DateTimeFormat().resolvedOptions().timeZone;
  return <SessionCtx.Provider value={{ me, reload, can, tz }}>{children}</SessionCtx.Provider>;
}

export const useSession = () => useContext(SessionCtx);
