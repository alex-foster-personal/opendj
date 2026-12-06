// requirement: PERFMODE-16004
// requirement: PERFMODE-17224
/**
 * The start menu montage must reach the screen while the page is busy polling the engine
 * (Sat 5 Dec 2026, "The opendj app on my mac has no bg video").
 *
 * Chromium hands a <video>'s own request the lowest priority, and the engine origin is
 * HTTP/1.1 with six sockets per host. The installed app polls that origin all the time
 * (app-update status, link, b2b, telemetry, comments, long polls), so a fetch was always
 * waiting at a higher priority and the montage request sat in the queue: on the owner's Mac
 * it went out 11 minutes after the menu opened in one session and never in the other. This
 * test runs the real module and the real browser environment in Chromium against a local
 * server whose slow endpoint is polled by more loops than there are sockets.
 *
 * The video is a synthetic two-second test pattern (fixtures/montage-testsrc.webm), served
 * at both montage paths as WebM, so the test needs no H.264 decoder and no owner footage.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

import { build } from './esbuild-tsconfig.mjs';

const root = fileURLToPath(new URL('../..', import.meta.url));
const video = readFileSync(new URL('./fixtures/montage-testsrc.webm', import.meta.url));
/** More loops than Chromium's six sockets per host, so a fetch is always queued. */
const POLL_LOOPS = 16;
const POLL_MS = 1500;
/** Unloaded, the fixture plays in well under a second; starved, it never does. */
const SHOW_WITHIN_MS = 10_000;

let browser;
let server;
let origin;
let bundle;

before(async () => {
	const result = await build({
		entryPoints: [`${root}src/lib/launch/start-menu-montage.ts`],
		bundle: true,
		write: false,
		format: 'iife',
		globalName: 'montage',
		platform: 'browser'
	});
	bundle = result.outputFiles[0].text;
	server = createServer((req, res) => {
		const path = new URL(req.url, 'http://x').pathname;
		if (path === '/slow') {
			setTimeout(() => res.writeHead(200, { 'content-type': 'text/plain' }).end('ok'), POLL_MS);
			return;
		}
		if (path === '/start-menu-montage/montage.mp4' || path === '/start-menu-montage/montage.webm') {
			res.writeHead(200, { 'content-type': 'video/webm', 'content-length': video.length });
			res.end(video);
			return;
		}
		if (path === '/montage.js') {
			res.writeHead(200, { 'content-type': 'text/javascript' }).end(bundle);
			return;
		}
		if (path === '/') {
			res.writeHead(200, { 'content-type': 'text/html' });
			res.end(
				'<!doctype html><html><body style="margin:0;background:#050505">' +
					'<div id="slot" style="position:fixed;inset:0"></div>' +
					'<script src="/montage.js"></script></body></html>'
			);
			return;
		}
		res.writeHead(404).end();
	});
	await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
	origin = `http://127.0.0.1:${server.address().port}`;
	browser = await chromium.launch();
});

after(async () => {
	await browser?.close();
	server?.closeAllConnections();
	await new Promise((resolve) => server?.close(resolve) ?? resolve());
});

test('if engine polling on the same origin keeps the montage off screen, then broken', async () => {
	const page = await browser.newPage();
	try {
		await page.goto(origin);
		const shownAfterMs = await page.evaluate(
			async ({ loops, showWithinMs }) => {
				let polling = true;
				for (let i = 0; i < loops; i += 1) {
					void (async () => {
						while (polling) await fetch(`/slow?loop=${i}&t=${Math.random()}`).catch(() => {});
					})();
				}
				await new Promise((resolve) => setTimeout(resolve, 300));
				const slot = document.getElementById('slot');
				const started = performance.now();
				// The app's env (StartMenu.svelte) with the frame clock swapped for a timer: the
				// load path under test is the module's own fetchMontageVideo.
				const env = {
					reducedMotion: () => false,
					afterPaint: (run) => {
						const id = setTimeout(run, 0);
						return () => clearTimeout(id);
					},
					createVideo: () => document.createElement('video'),
					loadVideo: window.montage.fetchMontageVideo,
					releaseVideo: window.montage.releaseMontageVideo,
					document,
					log: (message) => console.warn(`[start-menu] ${message}`)
				};
				const cleanup = window.montage.mountStartMenuMontage(slot, env);
				try {
					while (performance.now() - started < showWithinMs) {
						const v = slot.querySelector('video');
						if (v !== null && v.style.opacity === String(window.montage.MONTAGE_OPACITY))
							return Math.round(performance.now() - started);
						await new Promise((resolve) => setTimeout(resolve, 100));
					}
					return null;
				} finally {
					polling = false;
					cleanup();
				}
			},
			{ loops: POLL_LOOPS, showWithinMs: SHOW_WITHIN_MS }
		);
		assert.notEqual(
			shownAfterMs,
			null,
			`the montage was still transparent ${SHOW_WITHIN_MS} ms after mount with ${POLL_LOOPS} poll loops on its origin`
		);
	} finally {
		await page.close();
	}
});
