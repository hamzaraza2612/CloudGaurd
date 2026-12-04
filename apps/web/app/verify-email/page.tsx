"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { AuthCard } from "@/components/AuthCard";
import { ErrorBox, Notice, Spinner } from "@/components/ui";
import { api } from "@/lib/api";

function Verify() {
  const token = useSearchParams().get("token") || "";
  const [state, setState] = useState<"busy" | "ok" | unknown>("busy");
  useEffect(() => {
    api("/auth/verify-email", { method: "POST", body: { token } }).then(() => setState("ok")).catch(setState);
  }, [token]);
  return (
    <AuthCard title="Email verification">
      {state === "busy" ? <Spinner label="Verifying…" /> : state === "ok" ? <Notice>Your email is verified. <Link href="/dashboard" className="font-semibold underline">Go to dashboard</Link></Notice> : <ErrorBox error={state} />}
    </AuthCard>
  );
}

export default function Page() {
  return <Suspense><Verify /></Suspense>;
}
