/**
 * FXCAL-16897 / FXVERB-16896: one renderer CPU clock for color channels and reverb engines.
 * Real Chromium, seeded 30 s pink stereo, five renders per case, setup and scans outside timing.
 * [if] a raw channel exceeds 5% or a net FDN instance exceeds 1% [then] the budget fails.
 * [if] active output is silent, closed sends leak, or samples are non-finite [then] wiring fails.
 * [if] the CPU window is blind or the heavy control is cheap [then] measurement fails.
 */
import { expect, test, type CDPSession, type Page } from '@playwright/test';
import { build } from 'esbuild';
import os from 'node:os';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const AUDIO_SEC = 30;
/** CPU seconds per audio second for one channel: 5% of one core (#9777). */
const CPU_BUDGET_PER_CHANNEL = 0.05;
const REPEATS = 5;
const FDN_BUDGET_PER_INSTANCE = 0.01;
const ORIGIN = 'https://fx-cpu.test';
const TEMPO_BPM = 125;
const SAMPLE_RATE = 48000;

type Fx = typeof import('./support/fx-render-harness');
type Job = { input: [Float32Array, Float32Array]; start(): Promise<[Float32Array, Float32Array]> };
type Win = { __fx: Fx; __cpuJob: Job; __cpuOut: [Float32Array, Float32Array]; __fdnUrl: string };
type ProcessInfo = { id: number; type: string; cpuTime: number };
type Graph = 'channel' | 'harness' | 'heavy' | 'reverb';
type CaseSpec = {
	name: string;
	graph: Graph;
	instances: number;
	output: 'active' | 'silent';
	baseline: string;
	budget: 'channel' | 'fdn' | 'none';
	effect?: 'filter' | 'space' | 'echo';
	value?: number;
	reverb?: Parameters<Fx['reverbCpuGraph']>[0];
};

const EFFECT_CASES: CaseSpec[] = (['filter', 'space', 'echo'] as const).flatMap((effect) =>
	[0.5, 1].map((value) => ({
		name: `${effect} ${value === 0.5 ? 'idle' : 'engaged'}`,
		graph: 'channel',
		effect,
		value,
		instances: 1,
		output: 'active',
		baseline: 'harness',
		budget: 'channel'
	}))
);
const HARNESS_CASE: CaseSpec = {
	name: 'harness',
	graph: 'harness',
	instances: 1,
	output: 'active',
	baseline: 'harness',
	budget: 'none'
};
const HEAVY_CASE: CaseSpec = {
	name: 'heavy control',
	graph: 'heavy',
	instances: 8,
	output: 'active',
	baseline: 'harness',
	budget: 'none'
};
const REVERB_CASES: CaseSpec[] = [1, 4].flatMap((instances) =>
	(['graph-only', 'convolver-send-open', 'convolver-send-closed', 'fdn'] as const).map(
		(reverb) => ({
			name: `${reverb} x${instances}`,
			graph: 'reverb',
			reverb,
			instances,
			output: reverb === 'fdn' || reverb === 'convolver-send-open' ? 'active' : 'silent',
			baseline: reverb.startsWith('convolver') ? `graph-only x${instances}` : 'harness',
			budget: reverb === 'fdn' ? 'fdn' : 'none'
		})
	)
);

let page: Page;
let cdp: CDPSession;
const pageErrors: string[] = [];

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
	page.on('pageerror', (error) => pageErrors.push(error.message));
	await page.route(`${ORIGIN}/**`, (route) =>
		route.fulfill({ contentType: 'text/html', body: '<!doctype html><title>FX CPU</title>' })
	);
	await page.goto(`${ORIGIN}/`);
	await page.addScriptTag({ content: result.outputFiles[0].text });
	await page.evaluate(
		(source) => {
			(window as unknown as Win).__fdnUrl = URL.createObjectURL(
				new Blob([source], { type: 'text/javascript' })
			);
		},
		readFileSync(`${FRONTEND_ROOT}/src/lib/rb/reverb-fdn-processor.js`, 'utf8')
	);
	cdp = await browser.newBrowserCDPSession();
	expect(pageErrors).toEqual([]);
});

test.afterAll(async () => {
	await page.evaluate(() => URL.revokeObjectURL((window as unknown as Win).__fdnUrl));
	await cdp.detach();
	await page.close();
});

// ----------------------------------------------------------------- helpers

async function _rendererCpu(): Promise<number> {
	const res = (await cdp.send('SystemInfo.getProcessInfo')) as { processInfo: ProcessInfo[] };
	const renderers = res.processInfo.filter((p) => p.type === 'renderer');
	if (renderers.length === 0) throw new Error('SystemInfo.getProcessInfo has no renderer process');
	if (renderers.some((p) => !Number.isFinite(p.cpuTime) || p.cpuTime < 0))
		throw new Error('invalid renderer CPU counter');
	return renderers.reduce((acc, p) => acc + p.cpuTime, 0);
}

function _median(values: number[]): number {
	const sorted = [...values].sort((a, b) => a - b);
	const mid = Math.floor(sorted.length / 2);
	return sorted.length % 2 === 0 ? (sorted[mid - 1] + sorted[mid]) / 2 : sorted[mid];
}

/** One render of `spec`: CPU seconds per audio second across startRendering() alone. */
async function _cpuPerAudioSec(spec: CaseSpec): Promise<{ cpuSeconds: number; peaks: number[] }> {
	await page.evaluate(
		async ({ spec, seconds, tempo }) => {
			const w = window as unknown as Win;
			const fx = w.__fx;
			const noise = (ctx: BaseAudioContext, sec: number): AudioBuffer => {
				const b = ctx.createBuffer(2, Math.round(sec * ctx.sampleRate), ctx.sampleRate);
				for (let c = 0; c < 2; c++) {
					const d = b.getChannelData(c);
					for (let i = 0; i < d.length; i++)
						d[i] = (Math.random() * 2 - 1) * Math.exp(-i / d.length);
				}
				return b;
			};
			const passthrough: Parameters<Fx['prepareRender']>[0] = (_ctx, input, output) => {
				input.connect(output);
				return () => {};
			};
			const heavy: Parameters<Fx['prepareRender']>[0] = (ctx, input, output) => {
				for (let n = 0; n < 8; n++) {
					const conv = ctx.createConvolver();
					conv.normalize = true;
					conv.buffer = noise(ctx, 3);
					const trim = ctx.createGain();
					trim.gain.value = 1 / 16;
					input.connect(conv).connect(trim).connect(output);
				}
				return () => {};
			};
			const fixture = { kind: 'pink' as const, seconds };
			switch (spec.graph) {
				case 'channel': {
					const { effect, value } = spec;
					if (effect === undefined || value === undefined)
						throw new Error(`${spec.name}: channel needs effect and value`);
					const events = [{ t: 0, effect, value, echo_beats: 0.75 as const }];
					w.__cpuJob = await fx.prepareRender(fx.colorFxChannel(tempo), fixture, { events });
					break;
				}
				case 'harness':
					w.__cpuJob = await fx.prepareRender(passthrough, fixture, { events: [] });
					break;
				case 'heavy':
					w.__cpuJob = await fx.prepareRender(heavy, fixture, { events: [] });
					break;
				case 'reverb':
					if (spec.reverb === undefined) throw new Error('missing reverb config');
					w.__cpuJob = await fx.prepareRender(
						fx.reverbCpuGraph(spec.reverb, spec.instances, w.__fdnUrl),
						fixture,
						{ events: [] }
					);
					break;
				default: {
					const unhandled: never = spec.graph;
					throw new Error(`unknown CPU graph: ${unhandled}`);
				}
			}
		},
		{ spec, seconds: AUDIO_SEC, tempo: TEMPO_BPM }
	);
	const before = await _rendererCpu();
	await page.evaluate(async () => {
		const w = window as unknown as Win;
		w.__cpuOut = await w.__cpuJob.start();
	});
	const after = await _rendererCpu();
	// Scan both channels after the CPU sample; silent graphs are intentional controls.
	const channels = await page.evaluate(() =>
		(window as unknown as Win).__cpuOut.map((channel) => {
			let peak = 0;
			let nonFinite = 0;
			for (const value of channel) {
				if (!Number.isFinite(value)) nonFinite++;
				else peak = Math.max(peak, Math.abs(value));
			}
			return { frames: channel.length, peak, nonFinite };
		})
	);
	expect(pageErrors, spec.name).toEqual([]);
	for (const channel of channels) {
		expect(channel.frames, `${spec.name} frames`).toBe(AUDIO_SEC * SAMPLE_RATE);
		expect(channel.nonFinite, `${spec.name} non-finite samples`).toBe(0);
		if (spec.output === 'silent') expect(channel.peak, `${spec.name} closed send`).toBe(0);
		else expect(channel.peak, `${spec.name} active output`).toBeGreaterThan(1e-4);
	}
	const cpuSeconds = after - before;
	if (!Number.isFinite(cpuSeconds) || cpuSeconds <= 0)
		throw new Error(`${spec.name}: invalid CPU delta (${cpuSeconds})`);
	return { cpuSeconds, peaks: channels.map((c) => c.peak) };
}

async function _measureCase(spec: CaseSpec) {
	const renders = [];
	for (let i = 0; i < REPEATS; i++) renders.push(await _cpuPerAudioSec(spec));
	const samples = renders.map((r) => r.cpuSeconds / AUDIO_SEC);
	return {
		...spec,
		cpu_per_audio_sec: Math.min(...samples),
		median: _median(samples),
		samples,
		cpu_seconds: renders.map((r) => r.cpuSeconds),
		output_peaks: renders.map((r) => r.peaks)
	};
}

// ------------------------------------------------------------------- tests

test('one CPU method budgets color channels and FDN instances and detects heavy work', async ({
	browser
}, testInfo) => {
	test.setTimeout(900_000);
	const measurements: Awaited<ReturnType<typeof _measureCase>>[] = [];
	for (const spec of [HARNESS_CASE, ...EFFECT_CASES, ...REVERB_CASES, HEAVY_CASE])
		measurements.push(await _measureCase(spec));
	const row = (name: string) => {
		const result = measurements.find((m) => m.name === name);
		if (result === undefined) throw new Error(`missing CPU row ${name}`);
		return result;
	};
	const harness = row('harness');
	const cases = measurements.map((m) => ({
		...m,
		net_of_harness: m.cpu_per_audio_sec - harness.cpu_per_audio_sec,
		net_of_harness_per_instance: (m.cpu_per_audio_sec - harness.cpu_per_audio_sec) / m.instances,
		baseline_cpu_per_audio_sec: row(m.baseline).cpu_per_audio_sec,
		engine_per_instance: (m.cpu_per_audio_sec - row(m.baseline).cpu_per_audio_sec) / m.instances
	}));
	const ratios = [1, 4].map((instances) => {
		const engine = (config: string) => {
			const result = cases.find((m) => m.name === `${config} x${instances}`);
			if (result === undefined) throw new Error(`missing ${config}`);
			return result.engine_per_instance;
		};
		const convolver = engine('convolver-send-open');
		const ratio = engine('fdn') / convolver;
		return {
			instances,
			fdn_over_open_convolver: ratio,
			denominator_valid: Number.isFinite(convolver) && convolver > 0,
			one_third_rule_met: Number.isFinite(ratio) && convolver > 0 && ratio <= 1 / 3
		};
	});
	const cpus = os.cpus();
	const report = {
		method: 'cdp-renderer-cpu-startRendering-v1',
		captured_at: new Date().toISOString(),
		tested_revision: execFileSync('git', ['rev-parse', 'HEAD'], {
			cwd: FRONTEND_ROOT,
			encoding: 'utf8'
		}).trim(),
		working_tree_dirty:
			execFileSync('git', ['status', '--porcelain', '--untracked-files=no'], {
				cwd: FRONTEND_ROOT,
				encoding: 'utf8'
			}).trim().length > 0,
		fixture: {
			kind: 'seeded pink',
			seed: 7,
			level: 0.5,
			audio_sec: AUDIO_SEC,
			sample_rate: SAMPLE_RATE,
			channels: 2
		},
		repeats: REPEATS,
		budgets: { raw_channel: CPU_BUDGET_PER_CHANNEL, net_fdn_per_instance: FDN_BUDGET_PER_INSTANCE },
		cases,
		ratios,
		machine: {
			cpu_model: cpus[0].model,
			logical_cpus: cpus.length,
			platform: os.platform(),
			arch: os.arch(),
			chromium: browser.version()
		}
	};
	const json = JSON.stringify(report, null, 2);
	console.log(`fx-cpu.json ${json}`);
	await testInfo.attach('fx-cpu.json', { body: json, contentType: 'application/json' });
	for (const result of cases) {
		if (result.budget === 'channel')
			expect(result.cpu_per_audio_sec, result.name).toBeLessThanOrEqual(CPU_BUDGET_PER_CHANNEL);
		else if (result.budget === 'fdn')
			expect(result.net_of_harness_per_instance, result.name).toBeLessThanOrEqual(
				FDN_BUDGET_PER_INSTANCE
			);
	}
	for (const ratio of ratios) expect(ratio.denominator_valid, JSON.stringify(ratio)).toBe(true);
	const heavy = row('heavy control');
	expect(heavy.median, 'heavy vs passthrough').toBeGreaterThan(2 * harness.median);
	expect(heavy.median, 'heavy vs SPACE engaged').toBeGreaterThan(row('space engaged').median);
});
