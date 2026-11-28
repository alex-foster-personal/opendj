/**
 * Offline render checks for effects on main (FXCAL-16097, #9774): every effect
 * graph renders through `support/fx-render-harness.ts` in headless Chromium's
 * real OfflineAudioContext. SPACE and ECHO, driven by the shipped
 * `driveColorChannel`, are the first users and hold the COLORFX-03 thresholds.
 *
 * Runs under tests/e2e/playwright.fx-render.config.ts (no dev server); it
 * only visits about:blank.
 *
 * Requirements:
 *
 * - ✔︎ renderEffect returns the buffer plus peak dBFS, NaN / infinity / subnormal counts, detent max |out - in|,
 *   added latency in samples, click ratios on engage / switch / release and the time the tail falls below -90 dB.
 * - ✔︎ SPACE and ECHO pass COLORFX-03: detent bit-exact, RT60 within 25% of 2.6 s, first echo repeat within 2 ms
 *   of the division, below -90 dB by 11 s, click ratio at most 1.5.
 * - ✔︎ A stepped-switch mutant and a clipping mutant both fail the harness (positive controls).
 * - ✔︎ Fixtures are synthesized in the page (pink noise, a click train, a sine sweep).
 *
 * Acceptance tests:
 *
 * - [if] the detent leaks wet signal, or just past it is still dry [then ⛔️] the detent check fails or is blind.
 * - [if] the SPACE decay or the ECHO repeat time drifts from the shipped voicing [then ⛔️] the tail checks fail.
 * - [if] a switch steps a gain, or the output clips [then ⛔️] failures() is not empty, as the mutants show.
 */
import { expect, test, type Page } from '@playwright/test';
import { build } from 'esbuild';
import { fileURLToPath } from 'node:url';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SPACE_RT60_SEC = 2.6;
/** 3/4 beat at 125 BPM. */
const ECHO_DIVISION_SEC = 0.75 * (60 / 125);

type Fx = typeof import('./support/fx-render-harness');
type Win = { __fx: Fx };

let page: Page;

test.describe.configure({ mode: 'serial' });

test.beforeAll(async ({ browser }) => {
	const result = await build({
		entryPoints: [`${FRONTEND_ROOT}/tests/e2e/support/fx-render-harness.ts`],
		absWorkingDir: FRONTEND_ROOT,
		alias: { $lib: `${FRONTEND_ROOT}/src/lib` },
		bundle: true,
		format: 'iife',
		globalName: '__fx',
		platform: 'browser',
		write: false,
		logLevel: 'silent'
	});
	page = await browser.newPage();
	await page.goto('about:blank');
	await page.addScriptTag({ content: result.outputFiles[0].text });
});

test.afterAll(async () => {
	await page.close();
});

test('the detent is bit-exact for SPACE and ECHO, just past it is not, and every check is reported', async () => {
	const rows = await page.evaluate(async () => {
		const fx = (window as unknown as Win).__fx;
		const out: Record<
			string,
			{ checks: ReturnType<Fx['measure']>; failures: string[]; frames: number }
		> = {};
		for (const effect of ['space', 'echo'] as const) {
			for (const value of [0.5, 0.53]) {
				const r = await fx.renderEffect(
					fx.colorFxChannel(125),
					{ kind: 'pink', seconds: 3 },
					{ events: [{ t: 0, effect, value }] }
				);
				out[`${effect}@${value}`] = {
					checks: r.checks,
					failures: fx.failures(r.checks, { detentExact: true }),
					frames: r.out[0].length
				};
			}
		}
		return out;
	});
	for (const effect of ['space', 'echo']) {
		const center = rows[`${effect}@0.5`];
		expect(center.frames).toBe(3 * 48000);
		expect(center.failures, `${effect} at the detent`).toEqual([]);
		expect(center.checks.detentMaxAbsDiff).toBe(0);
		expect(center.checks.latencySamples).toBe(0);
		expect(center.checks.bad).toEqual({ nan: 0, inf: 0, subnormal: 0 });
		expect(Number.isFinite(center.checks.peakDbfs)).toBe(true);
		expect(center.checks.tailBelowFloorSec).toBeGreaterThan(2.9);
		const past = rows[`${effect}@0.53`];
		expect(
			past.checks.detentMaxAbsDiff,
			`${effect} just past the detent is not dry (control)`
		).toBeGreaterThan(1e-4);
		expect(past.failures.join(' ')).toContain('detent leaks');
	}
});

test('SPACE decays at its RT60 with no bad sample or clip', async () => {
	const r = await page.evaluate(async () => {
		const fx = (window as unknown as Win).__fx;
		const events = [
			{ t: 0, effect: 'space' as const, value: 1 },
			{ t: 0.2, value: 0.5 }
		];
		const { out, checks } = await fx.renderEffect(
			fx.colorFxChannel(null),
			{ kind: 'pink', seconds: 9, activeSec: 0.2 },
			{ events }
		);
		// SPACE_RT60_SEC is the low band's RT60 since the v2 impulse (#9819) damps
		// the band above 1414 Hz to half of it, so measure below that band.
		return { rt60: fx.schroederRt60(out, 0.21, 700), checks, failures: fx.failures(checks) };
	});
	expect(r.failures).toEqual([]);
	expect(r.rt60).toBeGreaterThan(SPACE_RT60_SEC * 0.75);
	expect(r.rt60).toBeLessThan(SPACE_RT60_SEC * 1.25);
	expect(r.checks.tailBelowFloorSec, 'the tail rings past the knob return').toBeGreaterThan(1);
});

test('ECHO repeats on the division and is below -90 dB by 11 s', async () => {
	const r = await page.evaluate(async () => {
		const fx = (window as unknown as Win).__fx;
		const events = [
			{ t: 0, effect: 'echo' as const, echo_beats: 0.75 as const, value: 0 },
			{ t: 0.1, value: 0.5 }
		];
		// The click comes 50 ms in, once the echo send's 10 ms ramp has opened.
		const { out, checks } = await fx.renderEffect(
			fx.colorFxChannel(125),
			{ kind: 'clicks', seconds: 12, startSec: 0.05 },
			{ events }
		);
		return {
			firstRepeat: fx.peakTimeSec(out, 0.25, 0.65) - 0.05,
			checks,
			failures: fx.failures(checks, { tailBySec: 11 })
		};
	});
	expect(r.failures).toEqual([]);
	expect(
		Math.abs(r.firstRepeat - ECHO_DIVISION_SEC),
		`first repeat at ${r.firstRepeat} s`
	).toBeLessThan(0.002);
	expect(r.checks.tailBelowFloorSec, 'repeats ring on after the knob returned').toBeGreaterThan(1);
});

test('engage, switches and release do not click; a stepped-switch mutant fails', async () => {
	const r = await page.evaluate(async () => {
		const fx = (window as unknown as Win).__fx;
		const automation = {
			events: [
				{ t: 0, effect: 'filter' as const, value: 0.5 },
				{ t: 0.5, value: 0.8 },
				{ t: 1.0, effect: 'space' as const },
				{ t: 2.0, effect: 'echo' as const },
				{ t: 3.0, effect: 'filter' as const },
				{ t: 3.5, value: 0.5 }
			],
			moves: [0.5, 1.0, 2.0, 3.0, 3.5],
			settled: [
				[0.1, 0.45],
				[0.6, 0.95],
				[1.5, 1.95],
				[2.5, 2.95],
				[3.2, 3.45],
				[3.7, 4.1]
			] as [number, number][]
		};
		const fixture = { kind: 'sweep' as const, seconds: 4.2, level: 0.25 };
		const shipped = await fx.renderEffect(fx.colorFxChannel(125), fixture, automation);
		// One reference for both: the mutant's own settled windows carry its echoed clicks.
		const reference = shipped.checks.clickReference;
		const stepped = await fx.renderEffect(fx.colorFxChannel(125, { stepped: true }), fixture, {
			...automation,
			clickReference: reference
		});
		return {
			shipped: { ratios: shipped.checks.clickRatios, failures: fx.failures(shipped.checks) },
			stepped: { ratios: stepped.checks.clickRatios, failures: fx.failures(stepped.checks) }
		};
	});
	expect(r.shipped.failures, JSON.stringify(r.shipped.ratios)).toEqual([]);
	expect(r.stepped.failures.join(' '), JSON.stringify(r.stepped.ratios)).toContain('click ratio');
});

test('a clipping mutant fails the harness; the shipped SPACE at full turn does not', async () => {
	const r = await page.evaluate(async () => {
		const fx = (window as unknown as Win).__fx;
		const automation = { events: [{ t: 0, effect: 'space' as const, value: 1 }] };
		const fixture = { kind: 'pink' as const, seconds: 2 };
		const shipped = await fx.renderEffect(fx.colorFxChannel(null), fixture, automation);
		const clipped = await fx.renderEffect(
			fx.colorFxChannel(null, { outputGain: 8 }),
			fixture,
			automation
		);
		return {
			shipped: fx.failures(shipped.checks),
			clipped: fx.failures(clipped.checks),
			peak: clipped.checks.peakDbfs
		};
	});
	expect(r.shipped).toEqual([]);
	expect(r.peak).toBeGreaterThan(0);
	expect(r.clipped.join(' ')).toContain('clips');
});
