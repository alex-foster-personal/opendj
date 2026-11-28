// requirement: WAVE-EQ-16447
/**
 * Frame cost of the waveform EQ redraw on the Web Audio engine (issue #16446).
 *
 * Two fixture decks play; deck 1's low EQ sweeps 0..1 every 16 ms for 5 s
 * through the real command path while rAF deltas are sampled. Run twice:
 * `wave_eq_reflect` on (the waveforms redraw with the knob) and off (the
 * control, same knob traffic, no redraw). Fixture tracks only, never a real
 * library.
 *
 * [if] redraw on does not report `wave_eq_source: "webaudio"` [then] broken:
 *   the measurement would not be measuring the feature (the gains themselves
 *   are pinned by tests/unit/wave-eq-webaudio.test.mjs).
 * [if] over three interleaved pairs the median redraw-on p95 frame interval is
 *   above 16.7 ms on a host whose control holds 16.7 ms, or more than 1 ms
 *   above the control's, or has more than one dropped frame (interval over
 *   25 ms) beyond the control [then] broken.
 *
 * Writes `test-results/wave-eq-redraw-frames.json` with every run. On demand:
 *
 *     WAVE_EQ_FRAMES=1 pnpm exec playwright test --config tests/e2e/playwright.performance.config.ts performance-wave-eq-redraw-frames.spec.ts
 */
import { expect, test, type Page } from '@playwright/test';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { FIXTURE_MANIFEST_PATH } from './playwright.performance.config';
import { fixtureManifestExists, readFixtureManifest } from './support/fixture-manifest';
import { dispatch, gotoPerformance, query, waitAudible } from './support/beat-sync-e2e';

const OUT_PATH = join(
	fileURLToPath(new URL('../..', import.meta.url)),
	'test-results',
	'wave-eq-redraw-frames.json'
);
const SWEEP_MS = 5_000;
const STEP_MS = 16;
const FRAME_BUDGET_MS = 16.7;
const DROPPED_FRAME_MS = 25;
const PAIRS = 3;

interface FrameRun {
	reflect: boolean;
	frames: number;
	p95_ms: number;
	max_ms: number;
	dropped: number;
	source: string;
}

function p95(values: number[]): number {
	const sorted = [...values].sort((a, b) => a - b);
	return sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))];
}

async function sweepAndSample(page: Page, reflect: boolean): Promise<FrameRun> {
	await dispatch(page, { type: 'wave_eq_reflect', enabled: reflect });
	// One evaluate for the whole sweep: the knob moves through the page's own IPC
	// and nothing crosses to Playwright per step (serializing each returned state
	// cost about 2 s of main thread per sweep, which dropped frames in both arms).
	const deltas = await page.evaluate(
		({ sweepMs, stepMs }) =>
			new Promise<number[]>((resolve, reject) => {
				const ipc = (
					window as unknown as {
						musicDjToolsPerformance?: { dispatch: (m: unknown) => Promise<unknown> };
					}
				).musicDjToolsPerformance;
				if (ipc === undefined) return reject(new Error('performance IPC is not installed'));
				const out: number[] = [];
				const t0 = performance.now();
				let last = t0;
				let i = 0;
				const timer = setInterval(() => {
					const value = Math.abs(((i++ * 0.02) % 2) - 1); // triangle 1 -> 0 -> 1
					ipc.dispatch({ type: 'eq', deck: 1, band: 'low', value }).catch(reject);
				}, stepMs);
				const tick = (now: number) => {
					out.push(now - last);
					last = now;
					if (now - t0 < sweepMs) requestAnimationFrame(tick);
					else {
						clearInterval(timer);
						resolve(out.slice(1));
					}
				};
				requestAnimationFrame(tick);
			}),
		{ sweepMs: SWEEP_MS, stepMs: STEP_MS }
	);
	await dispatch(page, { type: 'eq', deck: 1, band: 'low', value: 0.5 });
	const ui = (await query(page)).ui as { wave_eq_source: string };
	return {
		reflect,
		frames: deltas.length,
		p95_ms: p95(deltas),
		max_ms: Math.max(...deltas),
		dropped: deltas.filter((d) => d > DROPPED_FRAME_MS).length,
		source: ui.wave_eq_source
	};
}

test('the waveform EQ redraw holds the frame budget with two decks playing', async ({ page }) => {
	test.setTimeout(120_000);
	test.skip(
		process.env.WAVE_EQ_FRAMES !== '1',
		'frame bench, on demand: WAVE_EQ_FRAMES=1 (timing on shared CI hosts is noise)'
	);
	test.skip(!fixtureManifestExists(FIXTURE_MANIFEST_PATH), 'fixture library not built');
	const tracks = readFixtureManifest(FIXTURE_MANIFEST_PATH).tracks;
	expect(tracks.length, 'two fixture tracks').toBeGreaterThan(1);
	await gotoPerformance(page);
	await dispatch(page, { type: 'load', deck: 1, stable_id: tracks[0].stable_id });
	await dispatch(page, { type: 'load', deck: 2, stable_id: tracks[1].stable_id });
	await dispatch(page, { type: 'play', deck: 1, playing: true });
	await dispatch(page, { type: 'play', deck: 2, playing: true });
	await waitAudible(page, 1);
	await waitAudible(page, 2);

	// Interleaved pairs, so host drift lands on both arms alike.
	const runs: FrameRun[] = [];
	for (let pair = 0; pair < PAIRS; pair++) {
		runs.push(await sweepAndSample(page, false));
		runs.push(await sweepAndSample(page, true));
	}
	const arm = (reflect: boolean) => runs.filter((r) => r.reflect === reflect);
	const median = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];
	const control = {
		p95_ms: median(arm(false).map((r) => r.p95_ms)),
		dropped: median(arm(false).map((r) => r.dropped))
	};
	const redraw = {
		p95_ms: median(arm(true).map((r) => r.p95_ms)),
		dropped: median(arm(true).map((r) => r.dropped))
	};
	mkdirSync(dirname(OUT_PATH), { recursive: true });
	writeFileSync(OUT_PATH, JSON.stringify({ control, redraw, runs }, null, 2));
	console.log(`[wave-eq-frames] ${JSON.stringify({ control, redraw, runs })}`);

	for (const r of arm(true))
		expect(r.source, 'the page runs the Web Audio engine').toBe('webaudio');
	// The absolute budget is only meaningful where the control itself holds it.
	if (control.p95_ms <= FRAME_BUDGET_MS) {
		expect(redraw.p95_ms, 'median p95 frame interval with redraw on').toBeLessThanOrEqual(
			FRAME_BUDGET_MS
		);
	}
	expect(redraw.p95_ms, 'redraw adds no more than 1 ms to the control p95').toBeLessThanOrEqual(
		control.p95_ms + 1
	);
	expect(redraw.dropped, 'dropped frames beyond the control').toBeLessThanOrEqual(
		control.dropped + 1
	);
});
