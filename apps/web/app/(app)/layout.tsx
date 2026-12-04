"use client";

import { AppShell } from "@/components/AppShell";
import { TimeProvider } from "@/components/prefs";
import { SessionProvider } from "@/components/session";

export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <SessionProvider>
      <TimeProvider>
        <AppShell>{children}</AppShell>
      </TimeProvider>
    </SessionProvider>
  );
}
