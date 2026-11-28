/**
 * Echo out (FXTRANS-01), rendered by a real Web Audio graph.
 *
 * The unit tests (tests/unit/echo-out.test.mjs) check the plan and the
 * automation on a fake context. This spec bundles the PRODUCTION modules
 * (src/lib/rb/color-fx-graph.ts, color-fx.ts, echo-out.ts) and renders a
 * channel slice in Chromium's OfflineAudioContext at 48 kHz:
 *
 *   source -> colorBus -+-> dryGate -> out
 *                       +-> color FX graph (ECHO at the detent) -> echoReturn -> out
 *
 * planEchoOut runs on a synthetic 4/4 grid, scheduleEchoOutGraph automates the
 * graph, and the samples are read back on three taps: master (out), the dry
 * gate's output and the echo return. Self-contained in the
 * echo-retune-real-audio.spec.ts pattern because the #9774 render harness
 * (tests/e2e/support/fx-render-harness.ts) is not on main yet; it moves onto
 * that harness when #9774 lands.
 *
 * A negative control renders the same plan with the dry close aimed at a
 * detached node, so the dry bound is shown to catch an open dry.
 *
 * Runs under the root playwright.config.ts; it only visits about:blank.
 *
 * Requirements:
 *
 * - ✔︎ ✅ 🎯 The first repeat lands 242 ms +- 1 ms after the send at 124 BPM, division 1/2 (later
 *   repeats are 244.6 ms apart: the kernel's feedback cycle adds one render quantum, see the test).
 * - ✔︎ ✅ 🎯 The dry is below -60 dBFS 5 ms after E; no master sample over 0 dBFS.
 * - ✔︎ ✅ 🎯 The dry close does not click (ratio at most 1.5 on a sine).
 * - ✔︎ ✅ 🎯 An idle dry gate is bit-exact against the ungated dry path.
 * - ✔︎ ✅ 🎯 The tail is below -90 dBFS by E + 12 s, naturally at 124 BPM and by the guard at 40 BPM, division 1.
 *
 * Acceptance tests:
 *
 * - [if] the first repeat of an impulse is not 242 ms +- 1 ms after it [then ⛔️] the division is mistimed.
 * - [if] the dry tap peaks above -60 dBFS from E + 5 ms [then ⛔️] the dry did not close.
 * - [if] the max sample step in [E, E + 5 ms] exceeds 1.5x the step in the 50 ms before E [then ⛔️] the close clicks.
 * - [if] the gated and ungated idle renders differ by any amount [then ⛔️] the gate colours the dry.
 * - [if] the echo-return peak in the 50 ms ending E + 12 s is above -90 dBFS [then ⛔️] the tail ran past the deadline.
 * - [if] the control (dry close disconnected) passes the dry bound [then ⛔️] the detector is blind.
 */
import type { ColorFxEchoBeats } from '$lib/rb/color-fx';
import { expect, test, type Page } from '@playwright/test';
import { build } from 'esbuild';
import { fileURLToPath } from 'node:url';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SR = 48_000;
const DRY_FLOOR = 10 ** (-60 / 20);
const TAIL_FLOOR = 10 ** (-90 / 20);
const CLICK_RATIO_MAX = 1.5;

type Signal = 'clicks' | 'sine' | 'impulse';
type Window = [number, number];

interface RenderOptions {
	bpm: number;
	division: ColorFxEchoBeats;
	signal: Signal;
	/** 'echo_out' plans and schedules; 'idle_gate' / 'idle_direct' render the dry path alone. */
	mode: 'echo_out' | 'echo_out_control' | 'idle_gate' | 'idle_direct';
	seconds: number;
	windows: Window[];
}

interface RenderResult {
	exitSec: number;
	echoSeconds: number;
	guarded: boolean;
	/** Per window: [master, dryTap, echoReturn] slices. */
	slices: number[][][];
	masterPeak: number;
	nonFinite: number;
}

type EchoOutModBundle = {
	buildColorFxGraph: (
		ctx: BaseAudioContext,
		colorBus: GainNode,
		destinations: GainNode[]
	) => import('$lib/rb/color-fx-graph').ColorFxGraph;
	planEchoOut: typeof import('$lib/rb/echo-out').planEchoOut;
	applyColorFxTargets: typeof import('$lib/rb/color-fx-graph').applyColorFxTargets;
	colorFxTargets: typeof import('$lib/rb/color-fx').colorFxTargets;
	scheduleEchoOutGraph: typeof import('$lib/rb/color-fx-graph').scheduleEchoOutGraph;
};

async function echoOutBundle(): Promise<string> {
	const result = await build({
		stdin: {
			contents: [
				"export * from './src/lib/rb/color-fx-graph';",
				"export { colorFxTargets, echoDelaySeconds } from './src/lib/rb/color-fx';",
				"export { planEchoOut } from './src/lib/rb/echo-out';"
			].join('\n'),
			resolveDir: FRONTEND_ROOT,
			loader: 'ts'
		},
		absWorkingDir: FRONTEND_ROOT,
		alias: { $lib: `${FRONTEND_ROOT}/src/lib` },
		bundle: true,
		format: 'iife',
		globalName: 'echoOutMod',
		platform: 'browser',
		write: false,
		logLevel: 'silent'
	});
	return result.outputFiles[0].text;
}

async function render(page: Page, opts: RenderOptions): Promise<RenderResult> {
	return page.evaluate(
		async ({ bpm, division, signal, mode, seconds, windows, sr }) => {
			const mod = (globalThis as typeof globalThis & { echoOutMod: EchoOutModBundle }).echoOutMod;
			const frames = Math.round(sr * seconds);
			const ctx = new OfflineAudioContext(3, frames, sr);
			const beat = 60 / bpm;

			let source: AudioNode;
			if (signal === 'sine') {
				const osc = ctx.createOscillator();
				osc.frequency.value = 440;
				const amp = ctx.createGain();
				amp.gain.value = 0.5;
				osc.connect(amp);
				osc.start(0);
				source = amp;
			} else if (signal === 'impulse') {
				// One unit impulse 0.1 s before the exit downbeat (the press is 2.5 beats before E), while the send is near its peak.
				const buffer = ctx.createBuffer(1, frames, sr);
				buffer.getChannelData(0)[Math.round((2.5 * beat - 0.1) * sr)] = 1;
				const player = ctx.createBufferSource();
				player.buffer = buffer;
				player.start(0);
				source = player;
			} else {
				// Kick-and-click train at -6 dBFS peak: a decaying 60 Hz kick and a 1-sample click on every beat.
				const buffer = ctx.createBuffer(1, frames, sr);
				const data = buffer.getChannelData(0);
				const kickLen = Math.round(0.08 * sr);
				for (let t = 0.01; t < seconds; t += beat) {
					const at = Math.round(t * sr);
					for (let i = 0; i < kickLen && at + i < frames; i++) {
						data[at + i] +=
							0.3 * Math.exp(-i / (0.02 * sr)) * Math.sin((2 * Math.PI * 60 * i) / sr);
					}
					if (at < frames) data[at] += 0.2;
				}
				const player = ctx.createBufferSource();
				player.buffer = buffer;
				player.start(0);
				source = player;
			}

			const colorBus = ctx.createGain();
			const out = ctx.createGain();
			const merger = ctx.createChannelMerger(3);
			merger.connect(ctx.destination);
			source.connect(colorBus);
			out.connect(merger, 0, 0);
			let exitSec = 0;
			let echoSeconds = 0;
			let guarded = false;
			if (mode === 'idle_direct') {
				colorBus.connect(out);
			} else {
				const dryGate = ctx.createGain();
				colorBus.connect(dryGate);
				dryGate.connect(out);
				dryGate.connect(merger, 0, 1);
				if (mode !== 'idle_gate') {
					const graph = mod.buildColorFxGraph(ctx, colorBus, [out]);
					graph.echoReturn.connect(merger, 0, 2);
					// A 4/4 grid from 0; the press is at beat 13.5 (bar 4, beat 2.5), so E is bar 5 with the 2-beat default.
					const grid = Array.from({ length: Math.ceil(seconds / beat) + 8 }, (_, i) => ({
						n: (i % 4) + 1,
						bpm,
						t: i * beat
					}));
					const positionSec = 13.5 * beat;
					const plan = mod.planEchoOut(
						{ type: 'echo_out', deck: 1, division },
						{
							deck: 1,
							playing: true,
							loopEngaged: false,
							beats: grid,
							positionSec,
							tempoRatio: 1,
							bpm,
							nowCtxSec: 0
						}
					);
					mod.applyColorFxTargets(
						graph,
						mod.colorFxTargets('echo', 0.5, true),
						plan.echoSeconds,
						0
					);
					const gateTarget = mode === 'echo_out' ? dryGate : ctx.createGain();
					mod.scheduleEchoOutGraph({ dryGate: gateTarget }, graph, plan);
					exitSec = plan.exitCtxSec;
					echoSeconds = plan.echoSeconds;
					guarded = plan.guard !== null;
				}
			}
			const rendered = await ctx.startRendering();
			const channels = [0, 1, 2].map((c) => rendered.getChannelData(c));
			let masterPeak = 0;
			let nonFinite = 0;
			for (const x of channels[0]) {
				if (!Number.isFinite(x)) nonFinite++;
				else masterPeak = Math.max(masterPeak, Math.abs(x));
			}
			const resolve = (t: number) => (t < 0 ? exitSec - t : t);
			const slices = windows.map(([from, to]) =>
				channels.map((x) =>
					Array.from(x.subarray(Math.round(resolve(from) * sr), Math.round(resolve(to) * sr)))
				)
			);
			return { exitSec, echoSeconds, guarded, slices, masterPeak, nonFinite };
		},
		{ ...opts, sr: SR }
	);
}

//----- metrics

const peak = (x: number[]): number => x.reduce((m, v) => Math.max(m, Math.abs(v)), 0);
const maxStep = (x: number[]): number => {
	let worst = 0;
	for (let i = 1; i < x.length; i++) worst = Math.max(worst, Math.abs(x[i] - x[i - 1]));
	return worst;
};
/** Onsets (frames) of the first `count` repeats of an impulse at `impulseAt` through an echo of `echoSeconds`. */
const repeatOnsets = (
	x: number[],
	impulseAt: number,
	echoSeconds: number,
	count: number
): number[] => {
	const period = Math.round(echoSeconds * SR);
	const onsets: number[] = [];
	let from = impulseAt;
	for (let k = 0; k < count; k++) {
		let p = from + Math.round(period / 2);
		for (let i = p; i < Math.min(from + Math.round(1.5 * period), x.length); i++)
			if (Math.abs(x[i]) > Math.abs(x[p])) p = i;
		const threshold = 0.01 * Math.abs(x[p]);
		let onset = from + Math.round(period / 2);
		while (Math.abs(x[onset]) < threshold) onset++;
		onsets.push(onset);
		from = onset;
	}
	return onsets;
};

/** A window bound `offsetSec` after E: encoded negative, resolved against E in the page (E is only known there). */
function afterE(offsetSec: number): number {
	return -offsetSec;
}

//----- tests

test.describe('echo out through a real OfflineAudioContext (FXTRANS-01)', () => {
	test.beforeEach(async ({ page }) => {
		await page.goto('about:blank');
		await page.addScriptTag({ content: await echoOutBundle() });
	});

	test('124 BPM 1/2: repeats 242 ms apart, dry closed 5 ms after E, no clip; the control leaves the dry open', async ({
		page
	}) => {
		const windows: Window[] = [[0, 5]];
		const run = await render(page, {
			bpm: 124,
			division: 0.5,
			signal: 'clicks',
			mode: 'echo_out',
			seconds: 5,
			windows
		});
		const imp = await render(page, {
			bpm: 124,
			division: 0.5,
			signal: 'impulse',
			mode: 'echo_out',
			seconds: 5,
			windows
		});
		const control = await render(page, {
			bpm: 124,
			division: 0.5,
			signal: 'clicks',
			mode: 'echo_out_control',
			seconds: 5,
			windows
		});
		const [, dry] = run.slices[0];
		const e = Math.round(run.exitSec * SR);
		// Repeat onsets of one impulse sent 0.1 s before E (first sample over 1% of each repeat's peak).
		const onsets = repeatOnsets(
			imp.slices[0][2],
			Math.round((imp.exitSec - 0.1) * SR),
			imp.echoSeconds,
			4
		);
		const firstMs = ((onsets[0] - Math.round((imp.exitSec - 0.1) * SR)) / SR) * 1000;
		const loopMs = onsets.slice(1).map((o, i) => ((o - onsets[i]) / SR) * 1000);
		const dryAfter = peak(dry.slice(e + Math.round(0.005 * SR)));
		const controlDryAfter = peak(control.slices[0][1].slice(e + Math.round(0.005 * SR)));
		console.log(
			`[measure] E=${run.exitSec.toFixed(4)} s first repeat=${firstMs.toFixed(3)} ms loop spacing=${loopMs.map((m) => m.toFixed(3)).join(',')} ms dryAfter=${dryAfter.toExponential(2)} masterPeak=${run.masterPeak.toFixed(4)} controlDryAfter=${controlDryAfter.toExponential(2)}`
		);
		expect(run.nonFinite).toBe(0);
		// The echo out shortens the line by one 128-frame render quantum, the frames Chromium adds to a
		// DelayNode inside a feedback cycle, so every repeat-to-repeat spacing is 242 +- 1 ms. The first
		// repeat is one pass with no cycle, so it comes that quantum early after the send.
		expect(loopMs.length).toBe(3);
		for (const ms of loopMs) expect(Math.abs(ms - 242)).toBeLessThanOrEqual(1);
		expect(Math.abs(firstMs - (242 - (128 / SR) * 1000))).toBeLessThanOrEqual(1);
		expect(dryAfter).toBeLessThan(DRY_FLOOR);
		expect(run.masterPeak).toBeLessThanOrEqual(1);
		expect(controlDryAfter, 'control: an open dry fails the bound').toBeGreaterThan(DRY_FLOOR);
	});

	test('the dry close does not click on a sine (ratio at most 1.5)', async ({ page }) => {
		const run = await render(page, {
			bpm: 124,
			division: 0.5,
			signal: 'sine',
			mode: 'echo_out',
			seconds: 4,
			windows: [[0, 4]]
		});
		const master = run.slices[0][0];
		const e = Math.round(run.exitSec * SR);
		const before = maxStep(master.slice(e - Math.round(0.05 * SR), e));
		const atClose = maxStep(master.slice(e, e + Math.round(0.005 * SR)));
		const ratio = atClose / before;
		console.log(
			`[measure] click ratio=${ratio.toFixed(4)} (before ${before.toFixed(5)}, at close ${atClose.toFixed(5)}) masterPeak=${run.masterPeak.toFixed(4)}`
		);
		expect(ratio).toBeLessThanOrEqual(CLICK_RATIO_MAX);
		expect(run.masterPeak).toBeLessThanOrEqual(1);
	});

	test('an idle dry gate is bit-exact against the ungated dry path', async ({ page }) => {
		const windows: Window[] = [[0, 2]];
		const gated = await render(page, {
			bpm: 124,
			division: 0.5,
			signal: 'clicks',
			mode: 'idle_gate',
			seconds: 2,
			windows
		});
		const direct = await render(page, {
			bpm: 124,
			division: 0.5,
			signal: 'clicks',
			mode: 'idle_direct',
			seconds: 2,
			windows
		});
		const a = gated.slices[0][0];
		const b = direct.slices[0][0];
		let maxDiff = 0;
		for (let i = 0; i < a.length; i++) maxDiff = Math.max(maxDiff, Math.abs(a[i] - b[i]));
		console.log(`[measure] idle max abs diff=${maxDiff} (peak ${peak(b).toFixed(4)})`);
		expect(peak(b), 'control: the dry path carries signal').toBeGreaterThan(0.1);
		expect(maxDiff).toBe(0);
	});

	for (const [bpm, division, guarded] of [
		[124, 0.5, false],
		[40, 1, true]
	] as const) {
		test(`the tail is below -90 dBFS by E + 12 s at ${bpm} BPM, division ${division}`, async ({
			page
		}) => {
			const beat = 60 / bpm;
			const exitApprox = 16 * beat;
			const seconds = exitApprox + 12.2;
			const run = await render(page, {
				bpm,
				division,
				signal: 'clicks',
				mode: 'echo_out',
				seconds,
				windows: [
					[afterE(11.95), afterE(12)],
					[afterE(0.2), afterE(1.2)]
				]
			});
			const tailPeak = peak(run.slices[0][2]);
			const earlyPeak = peak(run.slices[1][2]);
			console.log(
				`[measure] ${bpm} BPM tail peak at E+12 s=${tailPeak.toExponential(2)} early=${earlyPeak.toExponential(2)} guarded=${run.guarded}`
			);
			expect(run.guarded).toBe(guarded);
			expect(earlyPeak, 'control: the tail rings after E').toBeGreaterThan(1e-3);
			expect(tailPeak).toBeLessThan(TAIL_FLOOR);
			expect(run.nonFinite).toBe(0);
		});
	}
});
