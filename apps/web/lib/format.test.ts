import { test } from "node:test";
import assert from "node:assert/strict";
import { ago, bytes, cleanLog, duration, pct } from "./format.ts";

test("bytes", () => {
  assert.equal(bytes(0), "0 B");
  assert.equal(bytes(1536), "1.5 KB");
  assert.equal(bytes(5 * 1024 ** 3), "5.0 GB");
  assert.equal(bytes(null), "—");
});

test("pct and duration", () => {
  assert.equal(pct(42.4), "42%");
  assert.equal(pct(3.14), "3.1%");
  assert.equal(duration(90061), "1d 1h");
});

test("ago", () => {
  const now = Date.parse("2026-01-01T00:10:00Z");
  assert.equal(ago("2026-01-01T00:09:30Z", now), "30s ago");
  assert.equal(ago(null, now), "never");
});

test("cleanLog strips terminal sequences but keeps text", () => {
  assert.equal(cleanLog("\u001b[31mred\u001b[0m text"), "red text");
  assert.equal(cleanLog("a\u0007b\u0000c"), "abc");
  assert.equal(cleanLog("<script>alert(1)</script>"), "<script>alert(1)</script>");
});
