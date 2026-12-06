"use client";

import { useApi } from "./hooks";

export type SetupState = { edition: "saas" | "company"; needs_setup: boolean; sso: "button" | "email" | null };

/** Which edition this install runs, and whether the first account still has to be created (public endpoint). */
export function useSetup() {
  return useApi<SetupState>("/setup");
}
