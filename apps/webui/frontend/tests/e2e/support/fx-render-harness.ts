/**
 * Offline render-check harness for effects (FXCAL-16097, #9774), ported from
 * COLORFX-03's color-fx-harness.ts on af--b2b-link and generalised over the
 * graph. `fx-render.spec.ts` bundles this file with esbuild into a blank
 * headless Chromium page; `renderEffect` renders any effect graph from a
 * synthesized fixture through a real OfflineAudioContext and returns the
 * buffer plus the per-check results. No audio file is read or committed.
 * `prepareRender` builds the same render but waits for `start()`, so a caller
 * can time `startRendering()` alone (fx-cpu.spec.ts, FXCAL-16897, #9777).
 *
 * The first users are the SHIPPED color FX channel (`colorFxChannel`, driven by
 * `driveColorChannel`) and its two positive-control mutants: `stepped` applies
 * the same targets as instant steps, `outputGain` boosts the output into
 * clipping.
 */
import {
	colorFxTargets,
	echoDelaySeconds,
	type ColorFxEchoBeats,
	type ColorFxEffect
} from '$lib/rb/color-fx';
import {
	attachSpace,
	buildColorFxGraph,
	driveColorChannel,
	type ColorChannelRuntime
} from '$lib/rb/color-fx-graph';
import { REVERB_FDN_PROCESSOR_NAME, reverbFdnProcessorOptions } from '$lib/rb/reverb-fdn';

export const SAMPLE_RATE = 48000;
/** Tail floor, dB re the fixture's peak. */
export const FLOOR_DB = -90;
/** A move's second-difference peak may be at most this times the settled peak. */
export const CLICK_RATIO_MAX = 1.5;
const MIN_NORMAL = 1.1754943508222875e-38;
const QUANTUM_SEC = 128 / SAMPLE_RATE;
const LATENCY_MAX_FRAMES = 1024;

export type Stereo = [Float32Array<ArrayBuffer>, Float32Array<ArrayBuffer>];

export interface Fixture {
	kind: 'pink' | 'clicks' | 'sweep';
	seconds: number;
	/** Silence before the signal starts (0 when absent). */
	startSec?: number;
	/** Signal until this time, then silence; the whole render when absent. */
	activeSec?: number;
	/** clicks: spacing between unit clicks (one click when absent). */
	periodSec?: number;
	/** sweep: start and end frequency (exponential). */
	fromHz?: number;
	toHz?: number;
	level?: number;
}

/** One automation step; the factory's driver reads the rest of its fields. */
export type FxEvent<E> = E & { t: number };
export type FxDriver<E> = (event: FxEvent<E>) => void | Promise<void>;
/** Build the graph between `input` and `output` on `ctx`; return its driver. */
export type GraphFactory<E> = (
	ctx: BaseAudioContext,
	input: AudioNode,
	output: AudioNode
) => FxDriver<E> | Promise<FxDriver<E>>;

export type ReverbCpuConfig =
	'graph-only' | 'convolver-send-open' | 'convolver-send-closed' | 'fdn';

/** Parallel wet-only engines, with the same routing as the retired reverb CPU fixture. */
export function reverbCpuGraph(
	config: ReverbCpuConfig,
	instances: number,
	fdnUrl: string
): GraphFactory<never> {
	return async (ctx, input, output) => {
		if (!Number.isInteger(instances) || instances < 1) throw new Error('invalid instance count');
		if (config === 'fdn') await ctx.audioWorklet.addModule(fdnUrl);
		const sum = ctx.createGain();
		sum.gain.value = 0.25;
		sum.connect(output);
		for (let i = 0; i < instances; i++) {
			switch (config) {
				case 'graph-only':
				case 'convolver-send-open':
				case 'convolver-send-closed': {
					const graph = buildColorFxGraph(ctx, input, [sum]);
					if (config !== 'graph-only') attachSpace(ctx, graph);
					if (config === 'convolver-send-open') {
						graph.darkSend.gain.value = 1;
						graph.spaceIn.gain.value = 1;
					}
					break;
				}
				case 'fdn': {
					const node = new AudioWorkletNode(ctx, REVERB_FDN_PROCESSOR_NAME, {
						numberOfInputs: 1,
						numberOfOutputs: 1,
						outputChannelCount: [2],
						processorOptions: reverbFdnProcessorOptions(ctx.sampleRate)
					});
					node.onprocessorerror = () => {
						throw new Error('FDN processor failed');
					};
					input.connect(node).connect(sum);
					break;
				}
				default: {
					const unhandled: never = config;
					throw new Error(`unknown reverb CPU config: ${unhandled}`);
				}
			}
		}
		return () => {};
	};
}

export interface Automation<E> {
	events: FxEvent<E>[];
	/** Engage / switch / release times the click check watches. */
	moves?: number[];
	/** Clean windows [from, to) seconds the click reference peak comes from. */
	settled?: [number, number][];
	/** Use this reference peak instead of this render's own settled windows. */
	clickReference?: number;
}

export interface Checks {
	peakDbfs: number;
	bad: { nan: number; inf: number; subnormal: number };
	/** max |out - in| over the render: 0 is a bit-exact dry path. */
	detentMaxAbsDiff: number;
	/** Lag (frames) at which the output best matches the input. */
	latencySamples: number;
	clickReference: number;
	/** One ratio per move: its window's second-difference peak over the reference. */
	clickRatios: number[];
	/** Seconds from the start after which |out| stays below FLOOR_DB re the fixture peak. */
	tailBelowFloorSec: number;
}

export interface Limits {
	peakDbfs?: number;
	clickRatio?: number;
	detentExact?: boolean;
	tailBySec?: number;
}

function _seeded(seed: number): () => number {
	let state = seed >>> 0 || 1;
	return () => {
		state ^= state << 13;
		state ^= state >>> 17;
		state ^= state << 5;
		return ((state >>> 0) / 0xffffffff) * 2 - 1;
	};
}

/** The synthesized fixtures: seeded pink noise, a unit click train, an exponential sine sweep. */
export function makeFixture(f: Fixture): Stereo {
	const frames = Math.round(f.seconds * SAMPLE_RATE);
	const active = Math.min(frames, Math.round((f.activeSec ?? f.seconds) * SAMPLE_RATE));
	const left = new Float32Array(frames);
	const level = f.level ?? 0.5;
	const rand = _seeded(7);
	const pk = [0, 0, 0, 0, 0, 0, 0];
	const from = f.fromHz ?? 220;
	const rate = Math.log((f.toHz ?? 440) / from) / f.seconds;
	const period = f.periodSec === undefined ? Infinity : Math.round(f.periodSec * SAMPLE_RATE);
	const start = Math.round((f.startSec ?? 0) * SAMPLE_RATE);
	for (let i = start; i < active; i++) {
		const t = (i - start) / SAMPLE_RATE;
		if (f.kind === 'pink') {
			// Paul Kellet's pink filter (-3 dB/octave).
			const w = rand();
			pk[0] = 0.99886 * pk[0] + w * 0.0555179;
			pk[1] = 0.99332 * pk[1] + w * 0.0750759;
			pk[2] = 0.969 * pk[2] + w * 0.153852;
			pk[3] = 0.8665 * pk[3] + w * 0.3104856;
			pk[4] = 0.55 * pk[4] + w * 0.5329522;
			pk[5] = -0.7616 * pk[5] - w * 0.016898;
			left[i] = (pk[0] + pk[1] + pk[2] + pk[3] + pk[4] + pk[5] + pk[6] + w * 0.5362) * 0.1 * level;
			pk[6] = w * 0.115926;
		} else if (f.kind === 'clicks') {
			left[i] = (i - start) % period === 0 ? level : 0;
		} else {
			left[i] = level * Math.sin((2 * Math.PI * from * (Math.exp(rate * t) - 1)) / rate);
		}
	}
	return [left, left.slice()];
}

function _peak(s: Stereo, from = 0, to = s[0].length): number {
	let peak = 0;
	for (const ch of s) for (let i = from; i < to; i++) peak = Math.max(peak, Math.abs(ch[i]));
	return peak;
}

function _frames(seconds: number): number {
	return Math.round(seconds * SAMPLE_RATE);
}

/** Time (s) of the largest |left| sample in [from, to). */
export function peakTimeSec(s: Stereo, from: number, to: number): number {
	let best = from;
	for (let i = _frames(from), peak = -1; i < _frames(to); i++) {
		if (Math.abs(s[0][i]) > peak) [peak, best] = [Math.abs(s[0][i]), i / SAMPLE_RATE];
	}
	return best;
}

/** Peak |second difference| (the click detector) over [from, to) seconds, both channels. */
export function secondDiffPeak(s: Stereo, from: number, to: number): number {
	let peak = 0;
	for (const ch of s) {
		for (let i = Math.max(2, _frames(from)); i < _frames(to); i++)
			peak = Math.max(peak, Math.abs(ch[i] - 2 * ch[i - 1] + ch[i - 2]));
	}
	return peak;
}

/** `x` through an RBJ 2nd-order Butterworth lowpass at `hz`, run twice (24 dB/oct). */
function _lowpass(x: Float32Array, hz: number): Float64Array {
	const w = (2 * Math.PI * hz) / SAMPLE_RATE;
	const [alpha, cos] = [Math.sin(w) / (2 * Math.SQRT1_2), Math.cos(w)];
	const a0 = 1 + alpha;
	const [b0, b1, a1, a2] = [(1 - cos) / 2 / a0, (1 - cos) / a0, (-2 * cos) / a0, (1 - alpha) / a0];
	let y = Float64Array.from(x);
	for (let pass = 0; pass < 2; pass++) {
		const input = y;
		y = new Float64Array(input.length);
		for (let i = 0, x1 = 0, x2 = 0, y1 = 0, y2 = 0; i < input.length; i++) {
			y[i] = b0 * input[i] + b1 * x1 + b0 * x2 - a1 * y1 - a2 * y2;
			[x2, x1, y2, y1] = [x1, input[i], y1, y[i]];
		}
	}
	return y;
}

/**
 * RT60 by Schroeder backward integration (ISO 3382), fitted from -5 to -35 dB
 * after `from` s; with `lowpassHz`, of the band below it only.
 */
export function schroederRt60(s: Stereo, from: number, lowpassHz?: number): number {
	const start = _frames(from);
	const [l, r] = s.map((ch) => (lowpassHz === undefined ? ch : _lowpass(ch, lowpassHz)));
	const energy = new Float64Array(s[0].length - start);
	for (let i = energy.length - 1, acc = 0; i >= 0; i--) {
		acc += l[start + i] ** 2 + r[start + i] ** 2;
		energy[i] = acc;
	}
	let t5 = -1;
	for (let i = 0; i < energy.length; i++) {
		const db = 10 * Math.log10(energy[i] / energy[0]);
		if (t5 < 0 && db <= -5) t5 = i;
		if (db <= -35) return t5 < 0 ? Number.NaN : ((i - t5) / SAMPLE_RATE) * 2;
	}
	return Number.NaN;
}

function _latency(out: Stereo, input: Stereo): number {
	const n = Math.min(_frames(0.25), out[0].length - LATENCY_MAX_FRAMES);
	let [best, lag] = [-Infinity, 0];
	for (let l = 0; l <= LATENCY_MAX_FRAMES; l++) {
		let [dot, energy] = [0, 0];
		for (let i = 0; i < n; i++) {
			dot += out[0][i + l] * input[0][i];
			energy += out[0][i + l] ** 2;
		}
		const score = energy === 0 ? -Infinity : dot / Math.sqrt(energy);
		if (score > best) [best, lag] = [score, l];
	}
	return lag;
}

export function measure<E>(out: Stereo, input: Stereo, automation: Automation<E>): Checks {
	const bad = { nan: 0, inf: 0, subnormal: 0 };
	let detentMaxAbsDiff = 0;
	let last = -1;
	const floor = _peak(input) * 10 ** (FLOOR_DB / 20);
	for (let c = 0; c < 2; c++) {
		for (let i = 0; i < out[c].length; i++) {
			const v = out[c][i];
			if (Number.isNaN(v)) bad.nan++;
			else if (!Number.isFinite(v)) bad.inf++;
			else if (v !== 0 && Math.abs(v) < MIN_NORMAL) bad.subnormal++;
			detentMaxAbsDiff = Math.max(detentMaxAbsDiff, Math.abs(v - input[c][i]));
			if (Math.abs(v) > floor) last = Math.max(last, i);
		}
	}
	const settled = (automation.settled ?? []).map(([a, b]) => secondDiffPeak(out, a, b));
	const clickReference = automation.clickReference ?? Math.max(...settled);
	const peak = _peak(out);
	return {
		peakDbfs: peak === 0 ? -Infinity : 20 * Math.log10(peak),
		bad,
		detentMaxAbsDiff,
		latencySamples: _latency(out, input),
		clickReference,
		clickRatios: (automation.moves ?? []).map(
			(t) => secondDiffPeak(out, t - 0.005, t + 0.06) / clickReference
		),
		tailBelowFloorSec: (last + 1) / SAMPLE_RATE
	};
}

/** The checks that fail `limits`; empty means the render passes. */
export function failures(c: Checks, limits: Limits = {}): string[] {
	const out: string[] = [];
	if (!(c.peakDbfs <= (limits.peakDbfs ?? 0))) out.push(`peak ${c.peakDbfs.toFixed(2)} dBFS clips`);
	if (c.bad.nan + c.bad.inf + c.bad.subnormal > 0) out.push(`bad samples ${JSON.stringify(c.bad)}`);
	const worst = Math.max(0, ...c.clickRatios);
	if (!(worst <= (limits.clickRatio ?? CLICK_RATIO_MAX)))
		out.push(`click ratio ${worst.toFixed(2)}`);
	if (limits.detentExact === true && c.detentMaxAbsDiff !== 0)
		out.push(`detent leaks ${c.detentMaxAbsDiff}`);
	if (limits.tailBySec !== undefined && !(c.tailBelowFloorSec <= limits.tailBySec))
		out.push(`tail above ${FLOOR_DB} dB until ${c.tailBelowFloorSec.toFixed(2)} s`);
	return out;
}

/** Build the fixture, graph and automation; rendering waits for `start()`. */
export async function prepareRender<E>(
	factory: GraphFactory<E>,
	fixture: Fixture,
	automation: Automation<E>
): Promise<{ input: Stereo; start(): Promise<Stereo> }> {
	const input = makeFixture(fixture);
	const ctx = new OfflineAudioContext(2, input[0].length, SAMPLE_RATE);
	const buffer = ctx.createBuffer(2, input[0].length, SAMPLE_RATE);
	buffer.copyToChannel(input[0], 0);
	buffer.copyToChannel(input[1], 1);
	const source = ctx.createBufferSource();
	source.buffer = buffer;
	const inlet = ctx.createGain();
	source.connect(inlet);
	source.start(0);
	const drive = await factory(ctx, inlet, ctx.destination);
	// One suspend per render quantum: Chromium refuses two suspends at one time.
	const slots = new Map<number, FxEvent<E>[]>();
	for (const event of [...automation.events].sort((a, b) => a.t - b.t)) {
		if (event.t <= 0) await drive(event);
		else
			slots.set(Math.round(event.t / QUANTUM_SEC), [
				...(slots.get(Math.round(event.t / QUANTUM_SEC)) ?? []),
				event
			]);
	}
	const commands: Promise<void>[] = [];
	for (const [key, events] of slots) {
		if (key * QUANTUM_SEC >= fixture.seconds) continue;
		commands.push(
			ctx.suspend(key * QUANTUM_SEC).then(async () => {
				for (const event of events) await drive(event);
				await ctx.resume();
			})
		);
	}
	return {
		input,
		start: async () => {
			// Keep the offline clock suspended until each async driver finishes,
			// and surface failures while leaving setup outside the CPU window.
			const [rendered] = await Promise.all([ctx.startRendering(), ...commands]);
			return [rendered.getChannelData(0), rendered.getChannelData(1)];
		}
	};
}

export async function renderEffect<E>(
	factory: GraphFactory<E>,
	fixture: Fixture,
	automation: Automation<E>
): Promise<{ out: Stereo; input: Stereo; checks: Checks }> {
	const { input, start } = await prepareRender(factory, fixture, automation);
	const out = await start();
	return { out, input, checks: measure(out, input, automation) };
}

// ----------------------------------------------------- first users: color FX

export interface ColorFxEvent {
	effect?: ColorFxEffect;
	value?: number;
	echo_beats?: ColorFxEchoBeats;
}

/**
 * The shipped color FX channel: a replica of deck-channel-graph.ts's FILTER
 * branches -> colorBus -> dryGate -> fader at FILTER bypass, driven by the
 * production `driveColorChannel`. Mutants: `stepped` re-applies the targets as
 * steps after each drive; `outputGain` scales the channel output.
 */
export function colorFxChannel(
	tempoBpm: number | null,
	mutant: { stepped?: boolean; outputGain?: number } = {}
): GraphFactory<ColorFxEvent> {
	return (ctx, input, output) => {
		const gain = (v: number): GainNode => {
			const g = ctx.createGain();
			g.gain.value = v;
			return g;
		};
		const biquad = (type: BiquadFilterType, hz: number): BiquadFilterNode => {
			const b = ctx.createBiquadFilter();
			b.type = type;
			b.frequency.value = hz;
			return b;
		};
		const [filterLp, filterHp] = [biquad('lowpass', 20000), biquad('highpass', 20)];
		const [filterDry, filterLpWet, filterHpWet] = [gain(1), gain(0), gain(0)];
		const [colorBus, dryGate, cue, fader] = [gain(1), gain(1), gain(1), gain(1)];
		for (const stage of [filterDry, filterLp, filterHp]) input.connect(stage);
		filterLp.connect(filterLpWet);
		filterHp.connect(filterHpWet);
		for (const branch of [filterDry, filterLpWet, filterHpWet]) branch.connect(colorBus);
		colorBus
			.connect(dryGate)
			.connect(fader)
			.connect(gain(mutant.outputGain ?? 1))
			.connect(output);
		dryGate.connect(cue); // the cue bus is not under test
		const rt: ColorChannelRuntime = {
			nodes: {
				high: input,
				filterLp,
				filterHp,
				filterDry,
				filterLpWet,
				filterHpWet,
				colorBus,
				dryGate,
				cue,
				fader
			},
			graph: null,
			crush: null,
			spaceQuietSince: null
		};
		let state = {
			effect: 'filter' as ColorFxEffect,
			value: 0.5,
			echo_beats: 0.75 as ColorFxEchoBeats
		};
		return (event) => {
			state = { ...state, ...event };
			driveColorChannel(
				rt,
				{ effect: state.effect, echo_beats: state.echo_beats },
				tempoBpm,
				state.value,
				0.5
			);
			if (mutant.stepped !== true) return;
			const t = colorFxTargets(
				state.effect,
				state.value,
				echoDelaySeconds(state.echo_beats, tempoBpm) !== null
			);
			const now = ctx.currentTime;
			const step = (p: AudioParam, v: number): void => {
				p.cancelScheduledValues(now);
				p.setValueAtTime(v, now);
			};
			step(filterLp.frequency, t.filter.lpHz);
			step(filterHp.frequency, t.filter.hpHz);
			step(filterDry.gain, t.filter.dryGain);
			step(filterLpWet.gain, t.filter.lpWetGain);
			step(filterHpWet.gain, t.filter.hpWetGain);
			if (rt.graph === null) return;
			step(rt.graph.darkSend.gain, t.darkSend);
			step(rt.graph.brightSend.gain, t.brightSend);
			step(rt.graph.echoIn.gain, t.echoIn);
			step(rt.graph.spaceIn.gain, t.spaceIn);
		};
	};
}
