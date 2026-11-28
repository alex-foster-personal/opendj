// Shared real-browser harness for cdp-driver *.real.test.ts modules. Not matched by the test glob.
import { spawn, type ChildProcess } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { connect, createServer as createNetServer, type AddressInfo, type Socket } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before } from "node:test";
import { Cdp } from "./cdp-driver";
import { signalGroup, TaskkillUnavailableError } from "../electron/src/engine";
import { chromiumSandboxArgs } from "./chromium-sandbox";
import { findBrowser } from "./find-browser";
import { groupMembers, sweepGroup, type Member } from "./process-group";

async function freePort(): Promise<number> {
  const probe = createNetServer();
  await new Promise<void>((resolve) => probe.listen(0, "127.0.0.1", resolve));
  const { port } = probe.address() as AddressInfo;
  await new Promise<void>((resolve) => probe.close(() => resolve()));
  return port;
}

export const SLOW_MS = 800;
let site: Server;
export let origin = "";
let browser: ChildProcess;
let profile = "";
export let cdpBase = "";

let harnessInstalled = false;

/** Registers one shared browser harness when multiple *.real.test.ts files run in one process. */
export function installCdpRealHarness(): void {
  if (harnessInstalled) return;
  harnessInstalled = true;

  before(async () => {
    site = createServer((req, res) => {
      if (req.url === "/hang") {
        // Headers and half a page, then nothing: this document's load never fires.
        res.writeHead(200, { "content-type": "text/html" });
        res.write("<!doctype html><title>hang</title><p>");
        return;
      }
      if (req.url === "/slow.png") {
        // Holds the main document's load back well past the child frame's.
        setTimeout(() => {
          res.writeHead(204);
          res.end();
        }, SLOW_MS);
        return;
      }
      res.writeHead(200, { "content-type": "text/html" });
      if (req.url === "/framed") {
        res.end(
          `<!doctype html><title>framed</title><iframe src="/frame"></iframe><img src="/slow.png">`,
        );
        return;
      }
      const title =
        req.url === "/next" ? "next page" : req.url === "/frame" ? "frame" : "first page";
      res.end(`<!doctype html><title>${title}</title><p id="p">${title}</p>`);
    });
    await new Promise<void>((resolve) => site.listen(0, "127.0.0.1", resolve));
    origin = `http://127.0.0.1:${(site.address() as AddressInfo).port}`;

    const port = await freePort();
    cdpBase = `http://127.0.0.1:${port}`;
    profile = mkdtempSync(join(tmpdir(), "cdp-real-"));
    const args = [
      "--headless=new",
      `--remote-debugging-port=${port}`,
      `--user-data-dir=${profile}`,
      "--no-first-run",
      "--no-default-browser-check",
      ...chromiumSandboxArgs(),
      `${origin}/`,
    ];
    // Its own process group on POSIX, so the teardown reaches renderer and GPU
    // helpers too; Windows has no groups and signalGroup uses taskkill /T.
    browser = spawn(findBrowser(), args, { stdio: "ignore", detached: process.platform !== "win32" });
    const deadline = Date.now() + 30_000;
    for (;;) {
      let response: Response | null = null;
      try {
        // Bounded per request (body included): a listener that accepts but
        // never answers must not outlast the 30 s deadline (Codex on #6830).
        response = await fetch(`${cdpBase}/json/list`, { signal: AbortSignal.timeout(5_000) });
      } catch {
        // not listening yet, or no answer within 5 s: only the request is retried
      }
      if (response) {
        if (!response.ok)
          throw new Error(`CDP ${cdpBase}/json/list answered ${response.status}`);
        // A reply that is not the target list fails here, not as a timeout.
        const list = (await response.json()) as { url: string; title: string }[];
        // Listed is not loaded: wait for the served title, not just the URL.
        if (
          list.some((t) => t.url.startsWith(origin) && t.title === "first page")
        )
          break;
      }
      if (browser.exitCode !== null || browser.signalCode !== null)
        throw new Error(
          `browser exited with ${browser.exitCode ?? browser.signalCode} before CDP answered`,
        );
      if (Date.now() > deadline)
        throw new Error(`CDP on ${cdpBase} did not list ${origin} within 30 s`);
      await new Promise((r) => setTimeout(r, 100));
    }
  });

  after(async () => {
    // Stop the whole browser tree, not just its leader, and wait for the leader's
    // exit (bounded) so no helper still holds the profile when it is removed
    // (Windows refuses that; Codex on #6830).
    const pid = browser?.pid;
    try {
      if (pid !== undefined && process.platform === "win32" && (browser.exitCode !== null || browser.signalCode !== null))
        // taskkill /T walks only from a live leader and Windows has no group to sweep,
        // so a surviving helper cannot be found: fail rather than call this clean (Codex on #6830).
        throw new Error(`browser ${pid} exited before teardown; a helper may still hold ${profile} or the CDP port`);
      // Taken while the browser is alive, so the sweep can prove the group is still its
      // own after it exits (Codex on #6830).
      // A failed listing must not stop the cleanup below; the sweep then proves nothing.
      let remembered: Member[] = [];
      if (pid !== undefined && process.platform !== "win32" && browser.exitCode === null && browser.signalCode === null) {
        try {
          remembered = groupMembers(pid);
        } catch (error) {
          console.error(`could not list browser ${pid}'s group before stopping it: ${(error as Error).message}`);
        }
      }
      if (pid !== undefined && browser.exitCode === null && browser.signalCode === null) {
        const exited = new Promise<boolean>((r) => browser.once("exit", () => r(true)));
        const within = (ms: number) =>
          Promise.race([exited, new Promise<boolean>((r) => setTimeout(() => r(false), ms).unref())]);
        // On Windows a false means taskkill /T never reached the tree: force it, and fail
        // if even that cannot, since nothing else finds the helpers there (Codex on #6830).
        // No taskkill.exe to ask: kill the browser itself so the test leaves nothing
        // behind it can reach, then fail, since its helpers may survive (Codex on #6830).
        const signalTree = (signal: NodeJS.Signals): boolean => {
          try {
            return signalGroup(pid, signal);
          } catch (error) {
            if (error instanceof TaskkillUnavailableError) browser.kill("SIGKILL");
            throw error;
          }
        };
        const asked = signalTree("SIGTERM") || process.platform !== "win32";
        if (!asked || !(await within(10_000))) {
          if (!signalTree("SIGKILL") && process.platform === "win32") {
            // The browser itself is still ours to stop; its helpers cannot be proven gone.
            browser.kill("SIGKILL");
            await within(10_000);
            throw new Error(`taskkill /T /F could not stop browser ${pid}'s tree`);
          }
          if (!(await within(10_000)))
            throw new Error(`browser ${pid} survived SIGKILL for 10 s`);
        }
      }
      // A helper can outlive its leader: sweep what is left of the group, but only
      // while a remembered member proves its id was never reused (Codex on #6830).
      if (pid !== undefined && process.platform !== "win32") {
        const sweep = await sweepGroup(pid, remembered);
        if ("survived" in sweep)
          throw new Error(`browser ${pid}'s group still has ${sweep.survived.join(", ")} after SIGKILL`);
        if ("leftAlone" in sweep)
          throw new Error(
            `group ${pid} still has process(es) ${sweep.leftAlone.join(", ")} this run cannot prove are the browser's; left alone`,
          );
      }
    } finally {
      // Release every handle even when the stop failed, so the runner reports the
      // failure and exits instead of waiting on them (Codex on #6830).
      site?.closeAllConnections();
      site?.close();
      browser?.unref();
    }
    // Only once the tree is gone: a failed stop leaves the temp profile in place.
    if (profile)
      rmSync(profile, {
        recursive: true,
        force: true,
        maxRetries: 5,
        retryDelay: 200,
      });
  });
}

export type Internals = {
  _drop(): void;
  _opened: number;
  _pending: Map<number, unknown>;
  _eventWaiters: Map<string, unknown[]>;
  _target: { id: string } | null;
};
export const internals = (cdp: Cdp): Internals => cdp as unknown as Internals;
export const armed = (cdp: Cdp): number =>
  [...internals(cdp)._eventWaiters.values()].reduce((n, w) => n + w.length, 0);
export const until = async (check: () => boolean, what: string): Promise<void> => {
  const deadline = Date.now() + 10_000;
  while (!check()) {
    if (Date.now() > deadline) throw new Error(`never happened: ${what}`);
    await new Promise((r) => setTimeout(r, 10));
  }
};
/** A loopback port nothing listens on: Chromium answers it with its error page. */
export const refused = async (): Promise<string> => `http://127.0.0.1:${await freePort()}/`;

/**
 * Puts the browser's one page back on the first page over raw CDP. A driver cannot
 * always do it: a page left on an error page for some other port is listed under
 * that port's URL, which is not the app's, so no driver attaches to it.
 */
export async function backToFirstPage(): Promise<void> {
  const list = (await (
    await fetch(`${cdpBase}/json/list`, { signal: AbortSignal.timeout(5_000) })
  ).json()) as { id: string; type: string; url: string; webSocketDebuggerUrl: string }[];
  const page = list.find((t) => t.type === "page");
  if (!page) throw new Error("the browser has no page left");
  const socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  socket.send(JSON.stringify({ id: 1, method: "Page.navigate", params: { url: `${origin}/` } }));
  const deadline = Date.now() + 10_000;
  try {
    for (;;) {
      const now = (await (
        await fetch(`${cdpBase}/json/list`, { signal: AbortSignal.timeout(5_000) })
      ).json()) as { id: string; title: string; url: string }[];
      const current = now.find((t) => t.id === page.id);
      if (current?.title === "first page" && current.url.startsWith(origin)) break;
      if (Date.now() > deadline) throw new Error("the page never got back to the first page");
      await new Promise((r) => setTimeout(r, 50));
    }
  } finally {
    socket.close();
  }
  // Closing the raw setup session can briefly make Chromium list the page with
  // an empty URL. Require two consecutive good lists before the driver under test.
  let stableLists = 0;
  for (;;) {
    const now = (await (
      await fetch(`${cdpBase}/json/list`, { signal: AbortSignal.timeout(5_000) })
    ).json()) as { id: string; title: string; url: string }[];
    const current = now.find((t) => t.id === page.id);
    if (current?.title === "first page" && current.url.startsWith(origin)) stableLists += 1;
    else stableLists = 0;
    if (stableLists >= 2) return;
    if (Date.now() > deadline) throw new Error("the page URL did not settle after setup");
    await new Promise((r) => setTimeout(r, 20));
  }
}

/** A driver on the first page, dropped afterwards whatever the test did. */
export async function onFirstPage(body: (cdp: Cdp) => Promise<void>, timeoutMs?: number): Promise<void> {
  const cdp = new Cdp(cdpBase, origin, timeoutMs);
  try {
    await backToFirstPage();
    await body(cdp);
  } finally {
    internals(cdp)._drop();
  }
}

/**
 * A byte-for-byte TCP relay in front of the real CDP port. Chromium builds each
 * webSocketDebuggerUrl from the Host header it is asked on, so a driver pointed
 * here keeps every socket on the relay. `hold` stops one connection's
 * browser-to-driver bytes (its close frame and FIN included) until `release`,
 * which is how a test makes a real close land late. Nothing is rewritten.
 */
export async function startRelay(upstreamPort: number): Promise<{
  base: string;
  /** The open DevTools WebSocket connections (not the HTTP discovery ones). */
  webSockets: () => Socket[];
  listRequests: () => number;
  hold: (client: Socket) => void;
  release: (client: Socket) => void;
  close: () => void;
}> {
  type Pair = {
    client: Socket;
    upstream: Socket;
    ws: boolean;
    held: (string | Buffer)[] | null;
    ended: boolean;
  };
  const pairs: Pair[] = [];
  let listRequests = 0;
  const server = createNetServer((client) => {
    const upstream = connect(upstreamPort, "127.0.0.1");
    const pair: Pair = { client, upstream, ws: false, held: null, ended: false };
    pairs.push(pair);
    client.on("data", (chunk) => {
      // A DevTools socket opens with its upgrade request; discovery fetches do not.
      const request = chunk.toString("latin1");
      if (!pair.ws && request.startsWith("GET /devtools/")) pair.ws = true;
      listRequests += request.match(/^GET \/json\/list(?:[ ?]|$)/gm)?.length ?? 0;
      upstream.write(chunk);
    });
    client.on("end", () => upstream.end());
    upstream.on("data", (chunk) => (pair.held ? pair.held.push(chunk) : client.write(chunk)));
    upstream.on("end", () => (pair.held ? (pair.ended = true) : client.end()));
    for (const side of [client, upstream]) side.on("error", () => undefined);
    client.on("close", () => upstream.destroy());
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const find = (client: Socket) => pairs.find((p) => p.client === client);
  const base = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  const deadline = Date.now() + 5_000;
  for (;;) {
    const list = (await (
      await fetch(`${base}/json/list`, {
        headers: { connection: "close" },
        signal: AbortSignal.timeout(1_000),
      })
    ).json()) as { type: string; url: string }[];
    if (list.some((target) => target.type === "page" && target.url.startsWith(origin))) break;
    if (Date.now() >= deadline) throw new Error("the relay never listed the app page URL");
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  listRequests = 0;
  return {
    base,
    webSockets: () => pairs.filter((p) => p.ws && !p.client.destroyed).map((p) => p.client),
    listRequests: () => listRequests,
    hold: (client) => {
      const pair = find(client);
      if (pair) pair.held = [];
    },
    release: (client) => {
      const pair = find(client);
      if (!pair?.held) return;
      for (const chunk of pair.held) client.write(chunk);
      pair.held = null;
      if (pair.ended) client.end();
    },
    close: () => {
      for (const p of pairs) {
        p.client.destroy();
        p.upstream.destroy();
      }
      server.close();
    },
  };
}