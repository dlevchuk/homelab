import assert from "node:assert/strict";
import { test } from "node:test";
import worker from "./worker.mjs";

const tick = { scheduledTime: Date.UTC(2026, 11, 9, 10, 7) };

test("cron dispatches only the intended workflow and ref without an HTTP handler", async (t) => {
  const send = t.mock.method(globalThis, "fetch", async () => new Response(null, { status: 204 }));
  await worker.scheduled(tick, { GITHUB_DISPATCH_TOKEN: "test-secret" });
  assert.equal(send.mock.callCount(), 1);
  const [url, options] = send.mock.calls[0].arguments;
  assert.equal(url, "https://api.github.com/repos/dlevchuk/homelab/actions/workflows/power.yml/dispatches");
  assert.equal(options.method, "POST");
  assert.equal(options.redirect, "error");
  assert.equal(options.headers.Authorization, "Bearer test-secret");
  assert.deepEqual(JSON.parse(options.body), { ref: "main", inputs: { cloudflare_timer: true } });
  assert.equal(worker.fetch, undefined);
});

test("missing secret fails before a network call", async (t) => {
  const send = t.mock.method(globalThis, "fetch");
  await assert.rejects(worker.scheduled(tick, {}), /Missing GitHub dispatch secret/);
  assert.equal(send.mock.callCount(), 0);
});

test("an API rejection does not retry or include response details in the error", async (t) => {
  const send = t.mock.method(globalThis, "fetch", async () => new Response("private details", { status: 403 }));
  await assert.rejects(worker.scheduled(tick, { GITHUB_DISPATCH_TOKEN: "test-secret" }), {
    message: "GitHub rejected dispatch (HTTP 403)",
  });
  assert.equal(send.mock.callCount(), 1);
});
