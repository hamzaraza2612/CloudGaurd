export const STATE_TONE: Record<string, string> = { up: "running", down: "offline", pending: "pending", paused: "paused" };

export function uptimeLabel(v: number | null | undefined): string {
  return v === null || v === undefined ? "—" : `${v.toFixed(v >= 99.995 ? 0 : v >= 99 ? 2 : 1)}%`;
}
