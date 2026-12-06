/**
 * A deck's stretch worklet renders the same samples whichever way its decoded audio reached it
 * (PERFMODE-17229), rendered through real Web Audio in Chromium.
 *
 * A stem part's decoded channels are MOVED into its worklet (`pcmChannelsForWorklet` with
 * 'transfer', PERF-STEMDEC-05); a mix is COPIED ('copy'), because the main thread reads its
 * buffer again. Practice now builds stems on first use, and the next memory lever (one decoded
 * copy per deck) would move the mix too, so the samples a deck plays must not depend on the
 * handoff. This spec decodes a tracked MP3 fixture with the deck's decoder (decodeAudioData),
 * hands it to the pinned Signalsmith worklet with the deck's STRETCH_NODE_OPTIONS through the
 * PRODUCTION handoff, once copied and once moved, and renders 3 s from a fixed position in an
 * OfflineAudioContext.
 *
 * Requirements:
 *
 * - ✔︎ The moved render is sample-identical to the copied render (every sample, both channels).
 * - ✔︎ The move really moved: the handoff reports 'transfer' and the source channel reads empty.
 * - ✔︎ The copy left its source whole.
 * - ✔︎ The render is not silent (a silent pair would be trivially identical).
 *
 * Acceptance tests:
 *
 * - [if] any sample of the moved render differs from the copied render [then ⛔️] a deck plays different audio by handoff.
 * - [if] Chromium refuses the move and the test compares two copies [then ⛔️] the check is blind.
 * - [if] the render peak is under -40 dBFS [then ⛔️] the comparison proves nothing.
 *
 * Runs under the root playwright.config.ts on a synthetic origin; no port of its own.
 */
import { expect, test, type Page, type Route } from '@playwright/test';
import { build } from 'esbuild';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const FIXTURE_DIR = join(FRONTEND_ROOT, '../../../tests/fixtures/app-acceptance/library');
const ORIGIN = 'https://deck-pcm-handoff.invalid';
const SR = 48_000;
const RENDER_SEC = 3;
const START_SEC = 4.25;
const FIXTURES = ['05-acceptance-a-minor.mp3', '04-acceptance-kick-124.mp3'];

type HandoffBundle = typeof import('../../src/lib/rb/stretch-pcm-handoff') &
	Pick<
		typeof import('../../src/lib/rb/stretch-adapter'),
		'STRETCH_NODE_OPTIONS' | 'buildStretchSchedule'
	> &
	Pick<typeof import('../../src/lib/player/transport/schedule-math'), 'stretchScheduleChange'>;

interface Rendered {
	handoff: string;
	sourceLengthAfter: number;
	channels: number[][];
}

async function handoffBundle(): Promise<string> {
	const result = await build({
		stdin: {
			contents: [
				"export * from './src/lib/rb/stretch-pcm-handoff';",
				"export { STRETCH_NODE_OPTIONS, buildStretchSchedule } from './src/lib/rb/stretch-adapter';",
				"export { stretchScheduleChange } from './src/lib/player/transport/schedule-math';"
			].join('\n'),
			resolveDir: FRONTEND_ROOT,
			loader: 'ts'
		},
		absWorkingDir: FRONTEND_ROOT,
		alias: { $lib: `${FRONTEND_ROOT}/src/lib` },
		bundle: true,
		format: 'iife',
		globalName: 'pcmHandoff',
		platform: 'browser',
		write: false,
		logLevel: 'silent'
	});
	return result.outputFiles[0].text;
}

async function openPage(page: Page): Promise<void> {
	const moduleSource = readFileSync(
		join(FRONTEND_ROOT, 'node_modules/signalsmith-stretch/SignalsmithStretch.mjs'),
		'utf8'
	);
	await page.route(`${ORIGIN}/**`, (route: Route) => {
		const path = new URL(route.request().url()).pathname;
		if (path === '/') {
			return route.fulfill({
				status: 200,
				contentType: 'text/html',
				body: '<!doctype html><body></body>'
			});
		}
		if (path === '/SignalsmithStretch.mjs') {
			return route.fulfill({ status: 200, contentType: 'text/javascript', body: moduleSource });
		}
		const fixture = /^\/fixtures\/([\w.-]+\.mp3)$/.exec(path);
		if (fixture) {
			return route.fulfill({
				status: 200,
				contentType: 'audio/mpeg',
				body: readFileSync(join(FIXTURE_DIR, fixture[1]))
			});
		}
		return route.fulfill({ status: 404, body: 'not served' });
	});
	await page.goto(`${ORIGIN}/`);
	await page.addScriptTag({ content: await handoffBundle() });
}

async function render(page: Page, file: string, handoff: 'copy' | 'transfer'): Promise<Rendered> {
	return page.evaluate(
		async ({ file, handoff, sr, seconds, startSec }) => {
			const mod = (globalThis as unknown as { pcmHandoff: HandoffBundle }).pcmHandoff;
			// A fresh decode per render: a move empties the buffer it moves.
			const bytes = await (await fetch(`${location.origin}/fixtures/${file}`)).arrayBuffer();
			const ctx = new OfflineAudioContext(2, Math.round(seconds * sr), sr);
			const decoded = await ctx.decodeAudioData(bytes);
			const canMove = mod.probeChannelTransfer(
				() => ctx.createBuffer(1, 8, sr),
				(view) => structuredClone(view, { transfer: [view.buffer] })
			);
			const { channels, handoff: used } = mod.pcmChannelsForWorklet(decoded, handoff, canMove);
			const create = (await import(`${location.origin}/SignalsmithStretch.mjs`)).default;
			const node = await create(ctx, mod.STRETCH_NODE_OPTIONS);
			await node.addBuffers(
				channels,
				channels.map((channel) => channel.buffer)
			);
			node.connect(ctx.destination);
			await node.schedule(
				mod.buildStretchSchedule(0, mod.stretchScheduleChange(startSec, true, 1, true, 0, null))
			);
			const out = await ctx.startRendering();
			return {
				handoff: used,
				sourceLengthAfter: decoded.getChannelData(0).length,
				channels: [0, 1].map((c) => Array.from(out.getChannelData(c)))
			};
		},
		{ file, handoff, sr: SR, seconds: RENDER_SEC, startSec: START_SEC }
	);
}

for (const file of FIXTURES) {
	test(`moved and copied PCM render the same samples: ${file}`, async ({ page }) => {
		await openPage(page);
		const copied = await render(page, file, 'copy');
		const moved = await render(page, file, 'transfer');

		expect(copied.handoff).toBe('copy');
		expect(copied.sourceLengthAfter, 'a copy must leave its source whole').toBeGreaterThan(0);
		expect(moved.handoff, 'Chromium must move the channels, or this compares two copies').toBe(
			'transfer'
		);
		expect(moved.sourceLengthAfter, 'a move empties the source it moved').toBe(0);

		let peak = 0;
		let differing = 0;
		for (let c = 0; c < 2; c++) {
			for (let n = 0; n < copied.channels[c].length; n++) {
				peak = Math.max(peak, Math.abs(copied.channels[c][n]));
				if (copied.channels[c][n] !== moved.channels[c][n]) differing += 1;
			}
		}
		expect(20 * Math.log10(peak), 'a silent render proves nothing').toBeGreaterThan(-40);
		expect(differing, 'every sample of the moved render must equal the copied one').toBe(0);
	});
}
