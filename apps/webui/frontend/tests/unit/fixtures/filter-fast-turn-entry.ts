/**
 * Browser entry for filter-fast-turn.render.test.mjs (issue #10012).
 *
 * One render per case: an OfflineAudioContext whose first five output channels
 * are each the SHIPPED deck channel strip (`buildDeckChannelGraphCore`; decks
 * of two builds, each `xf` taken off master into its own merger input):
 * - ch0: seeded pink from the #9774 harness `makeFixture` (peak, bad samples, tail);
 * - ch1..3: sines at 100, 160 and 250 Hz (residual level after HP flicks);
 * - ch4: a 1 kHz sine. The click ratio is the worse of ch0 and ch4: broadband
 *   pink hides a corner step in its own second difference, a mid sine does not;
 * - ch5: the corner probe, a constant 1 through a gain glided by `glideCorner`
 *   exactly as the active side's corner is, so the render carries the corner Hz
 *   per frame and the metrics module's timeline is checked against it.
 * A flick is a staircase of knob steps landing on render quanta; each step drives
 * every strip through the production `applyColorFilterTargets` with the case's
 * glide domain, and sets the first-section Q from `filterResonanceParams` (the
 * graph does not take resonance yet, so the harness applies it). Only the
 * rune-backed hooks are neutral, as in wave-eq-webaudio-entry.ts.
 */
import { FILTER_GLIDE_DOMAIN, FILTER_GLIDE_S, type FilterGlideDomain } from '$lib/player/constants';
import { colorFxTargets } from '$lib/rb/color-fx';
import { glideCorner } from '$lib/rb/filter-glide';
import { COLOR_FX_RAMP_SEC, applyColorFilterTargets } from '$lib/rb/color-fx-graph';
import {
	buildDeckChannelGraphCore,
	type DeckChannelGraphHooks,
	type DeckChannelNodes
} from '$lib/rb/deck-channel-graph-core';
import type { DeckId } from '$lib/rb/deck-slots';
import {
	cornerTargetHz,
	cornerTimeline,
	spanDeliveredPct,
	timeToSemitoneSec,
	toneLevelDb,
	type FilterFlickSide,
	type KnobStep
} from '$lib/rb/filter-fast-turn-metrics';
import { FILTER_RES_DEFAULT, filterResonanceParams } from '$lib/rb/filter-resonance';
import type { MixerState } from '$lib/rb/mixer-types';
import { SAMPLE_RATE, makeFixture, measure, secondDiffPeak, type Stereo } from '../../e2e/support/fx-render-harness';

const QUANTUM = 128;
const TONES_HZ = [100, 160, 250] as const;
/** Click tone: a corner step shows in its second difference, which broadband pink hides. */
const CLICK_TONE_HZ = 1000;
/** Tone input amplitude: low enough that a resonant corner on a tone cannot clip the fixture. */
const TONE_AMPLITUDE = 0.1;
/** Residual tone window after gesture end: 5 cycles of 100 Hz. */
const TONE_WINDOW_SEC = 0.05;
const MIN_NORMAL = 1.1754943508222875e-38;

export interface FastTurnCase {
	id: string;
	side: FilterFlickSide;
	domain: FilterGlideDomain;
	/** Resonance knob 0..1 (0 = default, 1 = ceiling). */
	resonance: number;
	/** Gesture start and length (s); the knob leaves the detent for full travel. */
	t0: number;
	durationSec: number;
	/** Knob steps in the staircase. */
	steps: number;
	seconds: number;
	/** Input silent after this time (s). */
	activeSec: number;
	/** Clean windows the click reference comes from. */
	settled: [number, number][];
	/** Positive control: after the production drive, step every FILTER param to its target (no glide, no ramp). */
	stepped: boolean;
}

export interface FastTurnResult {
	id: string;
	gestureEndSec: number;
	spanDeliveredPct: number;
	timeToSemitoneSec: number;
	residualDb: Record<string, number> | null;
	/** Worst move's level-normalised curvature over its channel's settled one, pink and 1 kHz. */
	clickRatio: number;
	/** Which of the two the worst click ratio is on (0 pink, 1 the 1 kHz tone). */
	clickChannel: number;
	peakDbfs: number;
	/** Where the peak is: output channel (0 pink, 1..4 tones) and time (s). */
	peakAt: { channel: number; sec: number };
	bad: { nan: number; inf: number; subnormal: number };
	tailBelowFloorSec: number;
	/** Largest |log2(timeline / rendered corner)| over the render, octaves. */
	timelineMaxErrOct: number;
}

const HOOKS: DeckChannelGraphHooks = {
	trimStageGain: () => 1,
	colorFilterParamsForBuild: (_deck, value) => colorFxTargets('filter', value, false).filter,
	colorFxChannelBuilt: () => {},
	postFaderInsert: (_deck, fader) => fader,
	faderGainFor: (position) => position
};

/** `count` strips at the detent, strip i's output on merger input i. */
function _buildStrips(ctx: OfflineAudioContext, merger: ChannelMergerNode, count: number): DeckChannelNodes[] {
	const strips: DeckChannelNodes[] = [];
	while (strips.length < count) strips.push(..._buildFourDecks(ctx));
	strips.length = count;
	strips.forEach((n, i) => {
		n.xf.disconnect();
		n.xf.connect(merger, 0, i);
	});
	return strips;
}

/** Decks 1..4 of one channel graph build. */
function _buildFourDecks(ctx: OfflineAudioContext): DeckChannelNodes[] {
	const channel = { trim: 0.5, fader: 1, assign: 'THRU', cue_enabled: false, eq_low: 0.5, eq_mid: 0.5, eq_high: 0.5, filter: 0.5 };
	const mixerState = { channels: { 1: channel, 2: channel, 3: channel, 4: channel }, crossfader: 0.5 } as unknown as MixerState;
	const strips: DeckChannelNodes[] = [];
	buildDeckChannelGraphCore({
		...HOOKS,
		ctx: ctx as unknown as AudioContext,
		mixerState,
		masterGain: ctx.createGain(),
		externalMerger: null,
		routing: null,
		eqVoicing: 'current',
		cueSum: ctx.createGain(),
		xfGainFor: () => 1,
		onDeck: (deck: DeckId, n) => {
			strips[deck - 1] = n;
		}
	});
	if (strips.length !== 4 || strips.includes(undefined as unknown as DeckChannelNodes))
		throw new Error('the channel graph did not build decks 1..4');
	return strips;
}

/** Staircase: step k of n lands on the quantum nearest t0 + k * D / n, knob 0.5 -> full travel. */
function _staircase(c: FastTurnCase): KnobStep[] {
	const sign = c.side === 'hp' ? 1 : -1;
	return Array.from({ length: c.steps }, (_, i) => {
		const k = i + 1;
		const frame = Math.round(((c.t0 + (k * c.durationSec) / c.steps) * SAMPLE_RATE) / QUANTUM) * QUANTUM;
		return { frame, knob: 0.5 + (sign * 0.5 * k) / c.steps };
	});
}

function _driveStep(strips: DeckChannelNodes[], probe: GainNode, c: FastTurnCase, knob: number, now: number): void {
	const targets = colorFxTargets('filter', knob, false);
	glideCorner(probe.gain, cornerTargetHz(c.side, knob), now, SAMPLE_RATE, c.domain, FILTER_GLIDE_S);
	const { qDb } = filterResonanceParams(knob, c.resonance);
	for (const n of strips) {
		applyColorFilterTargets(n, targets, now, SAMPLE_RATE, { domain: c.domain, tauS: FILTER_GLIDE_S });
		for (const q of [n.filterLp.Q, n.filterHp.Q]) {
			q.cancelScheduledValues(now);
			q.setTargetAtTime(qDb, now, COLOR_FX_RAMP_SEC);
		}
		if (c.stepped) _stepFilter(n, targets.filter, now);
	}
}

function _stepFilter(n: DeckChannelNodes, f: ReturnType<typeof colorFxTargets>['filter'], now: number): void {
	const pairs: [AudioParam, number][] = [
		[n.filterLp.frequency, f.lpHz],
		[n.filterHp.frequency, f.hpHz],
		[n.filterDry.gain, f.dryGain],
		[n.filterLpWet.gain, f.lpWetGain],
		[n.filterHpWet.gain, f.hpWetGain]
	];
	for (const [p, v] of pairs) {
		p.cancelScheduledValues(now);
		p.setValueAtTime(v, now);
	}
}

function _bad(channels: Float32Array[]): FastTurnResult['bad'] {
	const bad = { nan: 0, inf: 0, subnormal: 0 };
	for (const ch of channels)
		for (const v of ch) {
			if (Number.isNaN(v)) bad.nan++;
			else if (!Number.isFinite(v)) bad.inf++;
			else if (v !== 0 && Math.abs(v) < MIN_NORMAL) bad.subnormal++;
		}
	return bad;
}

function _peak(channels: Float32Array[]): Pick<FastTurnResult, 'peakDbfs' | 'peakAt'> {
	let [peak, channel, frame] = [0, 0, 0];
	channels.forEach((ch, c) =>
		ch.forEach((v, i) => {
			if (Math.abs(v) > peak) [peak, channel, frame] = [Math.abs(v), c, i];
		})
	);
	return { peakDbfs: peak === 0 ? -Infinity : 20 * Math.log10(peak), peakAt: { channel, sec: frame / SAMPLE_RATE } };
}

/** Second-difference peak over sample peak in [from, to): the curvature a click adds, whatever the level. */
function _curvature(s: Stereo, from: number, to: number): number {
	let peak = 0;
	for (let i = Math.round(from * SAMPLE_RATE); i < Math.round(to * SAMPLE_RATE); i++) peak = Math.max(peak, Math.abs(s[0][i]));
	return peak === 0 ? 0 : secondDiffPeak(s, from, to) / peak;
}

/** Worst move window's `read` over the largest settled one, one channel. */
function _channelClickRatio(ch: Float32Array, moves: number[], settled: [number, number][], read: (s: Stereo, from: number, to: number) => number): number {
	const s: Stereo = [ch, ch] as Stereo;
	const reference = Math.max(...settled.map(([a, b]) => read(s, a, b)));
	return Math.max(0, ...moves.map((t) => read(s, t - 0.005, t + 0.06) / reference));
}

/**
 * Worst click ratio of the pink channel (the #9774 second-difference ratio) and the
 * 1 kHz tone (level-normalised curvature, so a resonant corner lifting the tone is
 * not read as a click; broadband pink hides a corner step, a mid sine does not).
 */
function _clickRatio(pink: Float32Array, tone: Float32Array, moves: number[], settled: [number, number][]): { ratio: number; channel: number } {
	const pinkRatio = _channelClickRatio(pink, moves, settled, secondDiffPeak);
	const toneRatio = _channelClickRatio(tone, moves, settled, _curvature);
	return toneRatio > pinkRatio ? { ratio: toneRatio, channel: 1 } : { ratio: pinkRatio, channel: 0 };
}

async function renderCase(c: FastTurnCase): Promise<FastTurnResult> {
	const input = makeFixture({ kind: 'pink', seconds: c.seconds, activeSec: c.activeSec });
	const frames = input[0].length;
	const ctx = new OfflineAudioContext(6, frames, SAMPLE_RATE);
	const merger = ctx.createChannelMerger(6);
	merger.connect(ctx.destination);
	const strips = _buildStrips(ctx, merger, 5);
	const startHz = cornerTargetHz(c.side, 0.5);
	const one = ctx.createConstantSource();
	const probe = ctx.createGain();
	probe.gain.value = startHz;
	one.connect(probe).connect(merger, 0, 5);
	one.start(0);
	const buffer = ctx.createBuffer(1, frames, SAMPLE_RATE);
	buffer.copyToChannel(input[0], 0);
	const pink = ctx.createBufferSource();
	pink.buffer = buffer;
	pink.connect(strips[0].trim);
	pink.start(0);
	[...TONES_HZ, CLICK_TONE_HZ].forEach((hz, i) => {
		const osc = ctx.createOscillator();
		osc.frequency.value = hz;
		const level = ctx.createGain();
		level.gain.value = TONE_AMPLITUDE;
		osc.connect(level).connect(strips[i + 1].trim);
		osc.start(0);
		osc.stop(c.activeSec);
	});
	const steps = _staircase(c);
	const commands = steps.map((s) =>
		ctx.suspend(s.frame / SAMPLE_RATE).then(() => {
			_driveStep(strips, probe, c, s.knob, ctx.currentTime);
			return ctx.resume();
		})
	);
	const [rendered] = await Promise.all([ctx.startRendering(), ...commands]);
	const channels = [0, 1, 2, 3, 4].map((i) => rendered.getChannelData(i));
	const endFrame = steps[steps.length - 1].frame;
	const gestureEndSec = endFrame / SAMPLE_RATE;
	const endHz = cornerTargetHz(c.side, steps[steps.length - 1].knob);
	const timeline = cornerTimeline(steps, c.side, c.domain, startHz, frames, SAMPLE_RATE, FILTER_GLIDE_S);
	const corner = rendered.getChannelData(5);
	let timelineMaxErrOct = 0;
	for (let i = 0; i < frames; i++)
		timelineMaxErrOct = Math.max(timelineMaxErrOct, Math.abs(Math.log2(timeline[i] / corner[i])));
	const out: Stereo = [channels[0], channels[0]];
	const moves = steps.map((s) => s.frame / SAMPLE_RATE);
	const checks = measure(out, input, { events: [], moves, settled: c.settled });
	const click = _clickRatio(channels[0], channels[4], moves, c.settled);
	return {
		id: c.id,
		gestureEndSec,
		spanDeliveredPct: spanDeliveredPct(timeline, startHz, endHz, endFrame),
		timeToSemitoneSec: timeToSemitoneSec(timeline, endHz, endFrame, SAMPLE_RATE),
		residualDb:
			c.side === 'hp'
				? Object.fromEntries(
						TONES_HZ.map((hz, i) => [
							String(hz),
							toneLevelDb(channels[i + 1], hz, gestureEndSec, TONE_WINDOW_SEC, SAMPLE_RATE, TONE_AMPLITUDE)
						])
					)
				: null,
		clickRatio: click.ratio,
		clickChannel: click.channel,
		..._peak(channels),
		bad: _bad(channels),
		tailBelowFloorSec: checks.tailBelowFloorSec,
		timelineMaxErrOct
	};
}

/** Every case at once: Chromium renders each OfflineAudioContext on its own thread. */
function renderAll(cases: FastTurnCase[]): Promise<FastTurnResult[]> {
	return Promise.all(cases.map(renderCase));
}

/** What production ships: the vetoes hold strictly here; any other configuration's veto set is pinned by the baseline. */
const SHIPPED = { domain: FILTER_GLIDE_DOMAIN, resonance: FILTER_RES_DEFAULT, glideS: FILTER_GLIDE_S, sampleRate: SAMPLE_RATE };

const harness = { renderAll, shipped: () => SHIPPED };
export type FilterFastTurnHarness = typeof harness;
(window as unknown as { filterFastTurnHarness: FilterFastTurnHarness }).filterFastTurnHarness = harness;
