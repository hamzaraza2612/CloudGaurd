import Link from "next/link";
import { ReactNode } from "react";
import { Logo } from "./AppShell";

export function AuthCard({ title, children, footer }: { title: string; children: ReactNode; footer?: ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center px-4 py-10">
      <Link href="/" className="mb-6"><Logo /></Link>
      <div className="w-full max-w-sm rounded-xl border border-zinc-200 bg-white p-6 shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
        <h1 className="mb-4 text-xl font-bold">{title}</h1>
        {children}
      </div>
      {footer && <div className="mt-4 text-sm text-zinc-500">{footer}</div>}
    </div>
  );
}
