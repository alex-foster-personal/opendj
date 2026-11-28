// Run: pnpm --dir apps/desktop exec tsx --test mcp/cdp-driver.real.test.ts mcp/cdp-driver-timeouts.real.test.ts
import assert from "node:assert/strict";
import { createServer as createNetServer, type AddressInfo, type Socket } from "node:net";
import { test } from "node:test";
import { Cdp, CdpTimeoutError } from "./cdp-driver";
import {
  cdpBase,
  installCdpRealHarness,
  internals,
  onFirstPage,
  origin,
} from "./cdp-real-harness";

installCdpRealHarness();

test("a CDP endpoint that never answers fails loudly instead of hanging", async () => {
  // A real listener that accepts the connection and never writes a byte.
  const held: Socket[] = [];
  const silent = createNetServer((socket) => held.push(socket));
  await new Promise<void>((resolve) => silent.listen(0, "127.0.0.1", resolve));
  const base = `http://127.0.0.1:${(silent.address() as AddressInfo).port}`;
  let hang: ReturnType<typeof setTimeout> | undefined;
  let captureHang: ReturnType<typeof setTimeout> | undefined;
  try {
    const failed = await Promise.race([
      new Cdp(base, origin, 300).status().catch((e: Error) => e),
      new Promise<"hung">((resolve) => (hang = setTimeout(() => resolve("hung"), 5_000))),
    ]);
    assert.notEqual(failed, "hung", "if a never-answering endpoint hangs the call then broken");
    assert.match(String(failed), /did not answer within 300 ms/);
    const started = Date.now();
    const captureFailed = await Promise.race([
      new Cdp(base, origin, 30_000, 500).screenshotBase64().catch((e: Error) => e),
      new Promise<"hung">((resolve) => (captureHang = setTimeout(() => resolve("hung"), 3_000))),
    ]);
    const elapsed = Date.now() - started;
    assert.notEqual(captureFailed, "hung", "if screenshot discovery uses the call timeout then broken");
    assert.ok(captureFailed instanceof CdpTimeoutError, `expected a timeout, got ${String(captureFailed)}`);
    assert.match(String(captureFailed), /did not answer within \d+ ms.*take the screenshot again/);
    assert.ok(elapsed < 2_000, `the 500 ms screenshot budget took ${elapsed} ms`);
    // Control: the request reached the listener, so the failure is its silence, not a refusal.
    assert.ok(held.length >= 1, "the silent listener was never reached");
  } finally {
    clearTimeout(hang);
    clearTimeout(captureHang);
    for (const socket of held) socket.destroy();
    silent.close();
  }
});

test("a capture that times out fails loudly and resets the session, never retakes silently", async () => {
  await onFirstPage(async () => {
    // A 1 ms budget: no real capture answers that fast, so this is a genuine timeout.
    const stalled = new Cdp(cdpBase, origin, undefined, 1);
    try {
      await stalled.execute("return 1;");
      assert.equal(internals(stalled)._opened, 1);
      const failed = await stalled.screenshotBase64().then(
        () => null,
        (e: unknown) => e,
      );
      assert.ok(failed instanceof CdpTimeoutError, `expected a timeout, got ${String(failed)}`);
      assert.match(String(failed), /timed out after 1 ms.*take the screenshot again/);
      assert.equal(internals(stalled)._opened, 1, "if the timeout was retaken silently then broken");
      // The stuck socket was dropped: the next call attaches afresh.
      assert.equal(await stalled.execute<number>("return 2;"), 2);
      assert.equal(internals(stalled)._opened, 2);
    } finally {
      internals(stalled)._drop();
    }
  });
});

test("control: a page script error is not mistaken for a timeout", async () => {
  await onFirstPage(async (cdp) => {
    const failed = await cdp.execute("throw new Error('timed out on purpose');").then(
      () => null,
      (e: unknown) => e,
    );
    assert.ok(failed instanceof Error);
    assert.ok(!(failed instanceof CdpTimeoutError), "if a message saying timed out reads as a timeout then broken");
  });
});