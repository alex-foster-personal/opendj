// Run: pnpm --dir apps/desktop exec tsx --test mcp/cdp-driver.real.test.ts mcp/cdp-driver-timeouts.real.test.ts
// The CDP driver against a REAL Chromium DevTools endpoint: real target
// discovery, real socket framing, real Runtime/Page replies, real reconnects,
// real error pages and a real listener that never answers. No test doubles;
// the driver's private counters are read, never replaced.
// Electron's window speaks the same protocol, so this is the endpoint the
// driver meets in `just electron-dev` minus the shell around it.
//
// Browser: CDP_TEST_BROWSER (a Chromium-family browser binary: Chromium, Chrome, Edge;
// not a raw Electron binary, which wants an app path, not a URL), else a
// Playwright Chromium under PLAYWRIGHT_BROWSERS_PATH or the usual install dirs,
// else Google Chrome on macOS. None found fails loudly, never skips.
import assert from "node:assert/strict";
import { test } from "node:test";
import { Cdp } from "./cdp-driver";
import {
  armed,
  cdpBase,
  installCdpRealHarness,
  internals,
  onFirstPage,
  origin,
  refused,
  SLOW_MS,
  startRelay,
  until,
} from "./cdp-real-harness";

installCdpRealHarness();

test("execute returns real values, undefined as null, and passes arguments", async () => {
  const cdp = new Cdp(cdpBase, origin);
  try {
    assert.equal(
      await cdp.execute<string>("return document.title;"),
      "first page",
    );
    assert.equal(await cdp.execute<unknown>("return undefined;"), null);
    // Control: a present falsy value is not swallowed by the undefined mapping.
    assert.equal(await cdp.execute<number>("return 0;"), 0);
    assert.equal(
      await cdp.execute<number>("return arguments[0] + 1;", [41]),
      42,
    );
    await assert.rejects(
      cdp.execute("throw new Error('boom');"),
      /page script threw: .*boom/,
    );
  } finally {
    (cdp as unknown as { _drop(): void })._drop();
  }
});

test("navigate waits for the new page's load on a real browser", async () => {
  const cdp = new Cdp(cdpBase, origin);
  try {
    await cdp.navigate(`${origin}/next`);
    assert.equal(
      await cdp.execute<string>("return document.title;"),
      "next page",
    );
    const shot = Buffer.from(await cdp.screenshotBase64(), "base64");
    assert.equal(
      shot.subarray(1, 4).toString("ascii"),
      "PNG",
      "a real PNG frame",
    );
  } finally {
    (cdp as unknown as { _drop(): void })._drop();
  }
});

test("overlapping calls share one socket", async () => {
  await onFirstPage(async (cdp) => {
    const values = await Promise.all([1, 2, 3].map((n) => cdp.execute<number>(`return ${n};`)));
    assert.deepEqual(values, [1, 2, 3]);
    assert.equal(internals(cdp)._opened, 1, "if overlapping calls each open a socket then broken");
  });
});

test("an old socket's late close does not fail a call sent on its replacement", async () => {
  await onFirstPage(async () => {
    const relay = await startRelay(Number(new URL(cdpBase).port));
    const cdp = new Cdp(relay.base, origin);
    try {
      let firstFailure: Error | null = null;
      const first = cdp
        .execute("await new Promise((r) => setTimeout(r, 5000)); return 1;")
        .catch((error: Error) => {
          firstFailure = error;
          return error;
        });
      await until(
        () => internals(cdp)._pending.size === 1 || firstFailure !== null,
        "the first call is in flight",
      );
      assert.equal(firstFailure, null, `the first call failed before it was sent: ${String(firstFailure)}`);
      const live = relay.webSockets();
      assert.equal(live.length, 1, "one DevTools socket through the relay");
      for (const socket of live) relay.hold(socket); // the old socket's close is held back
      internals(cdp)._drop(); // what a capture timeout does
      const second = cdp.execute<number>("await new Promise((r) => setTimeout(r, 1000)); return 2;");
      await until(() => internals(cdp)._pending.size === 2, "the retry is in flight on the new socket");
      for (const socket of live) relay.release(socket); // ...and lands now
      // Control: the call that really was on the closed socket fails loudly, so the
      // late close did reach the driver while the retry was still waiting.
      assert.match(String(await first), /socket closed/);
      assert.equal(internals(cdp)._pending.size, 1, "the retry is still pending after the late close");
      assert.equal(await second, 2);
      assert.equal(internals(cdp)._opened, 2);
    } finally {
      internals(cdp)._drop();
      relay.close();
    }
  });
});

test("after a reset, reconnect reuses the cached target without rediscovery", async () => {
  await onFirstPage(async () => {
    const relay = await startRelay(Number(new URL(cdpBase).port));
    const cdp = new Cdp(relay.base, origin);
    try {
      assert.equal(await cdp.execute<number>("return 1;"), 1);
      const targetId = internals(cdp)._target?.id;
      const listed = relay.listRequests();
      assert.ok(targetId, "the first connection did not cache its target");
      assert.equal(listed, 1, "the first connection must discover one target");

      internals(cdp)._drop(); // what a capture timeout does
      assert.equal(await cdp.execute<number>("return 2;"), 2);
      assert.equal(internals(cdp)._opened, 2);
      assert.equal(internals(cdp)._target?.id, targetId);
      assert.equal(relay.listRequests(), listed, "the reconnect must not pick a target again");
    } finally {
      internals(cdp)._drop();
      relay.close();
    }
  });
});

test("navigate resolves on its own document's load, not a child frame's or DOMContentLoaded", async () => {
  await onFirstPage(async (cdp) => {
    const started = Date.now();
    await cdp.navigate(`${origin}/framed`);
    const elapsed = Date.now() - started;
    assert.equal(await cdp.execute<string>("return document.readyState;"), "complete");
    assert.equal(await cdp.execute<boolean>("return document.images[0].complete;"), true);
    // The frame and DOMContentLoaded finish long before the held image.
    assert.ok(elapsed >= SLOW_MS - 50, `navigate returned after ${elapsed} ms, before the page loaded`);
    assert.equal(armed(cdp), 0);
  });
});

test("navigate throws on a failed load and returns at once on a same-document change", async () => {
  await onFirstPage(async (cdp) => {
    await assert.rejects(cdp.navigate(await refused()), /failed: net::ERR_CONNECTION_REFUSED/);
    assert.equal(armed(cdp), 0, "if a failed navigate leaves its waiter armed then broken");
    await cdp.navigate(`${origin}/`);
    await cdp.navigate(`${origin}/#x`);
    assert.equal(await cdp.execute<string>("return location.hash;"), "#x");
    assert.equal(armed(cdp), 0, "if a same-document navigate leaves its waiter armed then broken");
  });
});

test("a navigate whose load never fires fails loudly, not silently", async () => {
  await onFirstPage(async (cdp) => {
    await assert.rejects(cdp.navigate(`${origin}/hang`), /\(loader \w+\) not seen within 1000 ms/);
    assert.equal(armed(cdp), 0);
  }, 1_000);
});

test("status reads the live URL, not the one cached at connect", async () => {
  await onFirstPage(async (cdp) => {
    assert.equal(((await cdp.status()) as { ready: boolean }).ready, true);
    // Another origin on the same server: localhost is not 127.0.0.1.
    const elsewhere = `${origin.replace("127.0.0.1", "localhost")}/next`;
    await cdp.execute(`location.href = ${JSON.stringify(elsewhere)};`);
    let after = { ready: true, target: { url: "" } };
    for (let i = 0; i < 100 && after.target.url !== elsewhere; i++) {
      after = (await cdp.status()) as typeof after;
      await new Promise((r) => setTimeout(r, 50));
    }
    try {
      assert.equal(after.target.url, elsewhere);
      assert.equal(after.ready, false, "if a stale cached app URL reports ready then broken");
    } finally {
      // Only this session can bring it back: a fresh driver finds no app page to attach to.
      await cdp.navigate(`${origin}/`);
    }
  });
});

test("a window on an error page keeps its session so a navigate can bring it back", async () => {
  await onFirstPage(async (cdp) => {
    await assert.rejects(cdp.navigate(await refused()));
    const stranded = (await cdp.status()) as { ready: boolean; target: { url: string } };
    assert.equal(stranded.ready, false);
    assert.match(stranded.target.url, /^chrome-error:/);
    await cdp.navigate(`${origin}/`);
    assert.equal(((await cdp.status()) as { ready: boolean }).ready, true);
    assert.equal(internals(cdp)._opened, 1, "if the session on the window was dropped then broken");
  });
});

test("after a reset, a window sent off the app origin is reattached so a navigate can bring it home", async () => {
  await onFirstPage(async (cdp) => {
    // Another origin on the same server: localhost is not 127.0.0.1.
    const elsewhere = `${origin.replace("127.0.0.1", "localhost")}/next`;
    await cdp.navigate(elsewhere);
    assert.equal(((await cdp.status()) as { ready: boolean }).ready, false);
    internals(cdp)._drop(); // what a capture timeout does (Codex and Sol on #6830)
    await cdp.navigate(`${origin}/`);
    assert.equal(((await cdp.status()) as { ready: boolean }).ready, true);
    assert.equal(internals(cdp)._opened, 2, "if no fresh session reattached the known window then broken");
  });
});

test("control: a different app page still takes the session over", async () => {
  await onFirstPage(async (cdp) => {
    await assert.rejects(cdp.navigate(await refused()));
    const before = (await cdp.status()) as { target: { id: string } };
    const opened = (await (
      await fetch(`${cdpBase}/json/new?${encodeURIComponent(`${origin}/next`)}`, {
        method: "PUT",
        signal: AbortSignal.timeout(5_000),
      })
    ).json()) as { id: string };
    try {
      let now = { ready: false, target: { id: before.target.id } };
      for (let i = 0; i < 100 && !now.ready; i++) {
        now = (await cdp.status()) as typeof now;
        if (!now.ready) await new Promise((r) => setTimeout(r, 50));
      }
      assert.equal(now.ready, true);
      assert.equal(now.target.id, opened.id, "the driver must follow the app page, not cling on");
      assert.equal(internals(cdp)._opened, 2);
    } finally {
      await fetch(`${cdpBase}/json/close/${opened.id}`, { signal: AbortSignal.timeout(5_000) });
    }
  });
});