/**
 * Browser entry for wave-eq-webaudio.test.mjs (WAVE-EQ-16447).
 *
 * Builds the SHIPPED deck channel graph (`buildDeckChannelGraphCore`, the
 * builder production calls) on an OfflineAudioContext at given knob
 * positions, then:
 * - `gains` asks `webAudioBandGains` for that strip's band gains, and
 * - `measure` renders a sine at each band centre through the same strip and
 *   returns the settled output amplitude, an independent reading of the gain.
 * Only the rune-backed hooks are neutral: unity trim, FILTER build params from
 * `colorFxTargets('filter', ...)`, no colour-FX splice.
 */
import { colorFxTargets, type ColorFxEffect } from '$lib/rb/color-fx';
import {
	buildDeckChannelGraphCore,
	type DeckChannelGraphHooks,
	type DeckChannelNodes
} from '$lib/rb/deck-channel-graph-core';
import type { DeckId } from '$lib/rb/deck-slots';
import type { MixerState } from '$lib/rb/mixer-types';
import { CRUSH_HPF_Q } from '$lib/rb/color-fx-crush';
import {
	WAVE_BAND_CENTRES_HZ,
	memoWaveGainSource,
	webAudioBandGains,
	type WaveGainKnobs
} from '$lib/rb/wave-eq-webaudio';

const SR = 48000;
const DECK = 1 as DeckId;

const HOOKS: DeckChannelGraphHooks = {
	trimStageGain: () => 1,
	colorFilterParamsForBuild: (_deck, value) => colorFxTargets('filter', value, false).filter,
	colorFxChannelBuilt: () => {},
	postFaderInsert: (_deck, fader) => fader,
	faderGainFor: (position) => position
};

function buildStrip(ctx: BaseAudioContext, knobs: WaveGainKnobs): { nodes: DeckChannelNodes; out: GainNode } {
	const channel = { trim: 0.5, fader: 1, assign: 'THRU', cue_enabled: false, ...knobs };
	const mixerState = {
		channels: { 1: channel, 2: channel, 3: channel, 4: channel },
		crossfader: 0.5
	} as unknown as MixerState;
	const out = ctx.createGain();
	const cueSum = ctx.createGain();
	let nodes: DeckChannelNodes | null = null;
	buildDeckChannelGraphCore({
		...HOOKS,
		ctx: ctx as AudioContext,
		mixerState,
		masterGain: out,
		externalMerger: null,
		routing: null,
		eqVoicing: 'current',
		cueSum,
		xfGainFor: () => 1,
		onDeck: (deck, n) => {
			if (deck === DECK) nodes = n;
		}
	});
	if (nodes === null) throw new Error('the channel graph never built deck 1');
	return { nodes, out };
}

/** Band gains the module reports for a strip built at `knobs` (on a live-shaped context, nothing rendered). */
function gains(knobs: WaveGainKnobs, effect: ColorFxEffect, crushHpHz: number | null = null) {
	const ctx = new OfflineAudioContext(1, 128, SR);
	const { nodes } = buildStrip(ctx, knobs);
	let crushHighpass: BiquadFilterNode | null = null;
	if (crushHpHz !== null) {
		crushHighpass = ctx.createBiquadFilter();
		crushHighpass.type = 'highpass';
		crushHighpass.Q.value = CRUSH_HPF_Q;
		crushHighpass.frequency.value = crushHpHz;
	}
	return webAudioBandGains({ strip: nodes, knobs, effect, crushHighpass });
}

/** Settled output amplitude of a unit sine at each band centre through the real strip at `knobs` (FILTER effect). */
async function measure(knobs: WaveGainKnobs): Promise<number[]> {
	const out: number[] = [];
	for (const hz of WAVE_BAND_CENTRES_HZ) {
		const ctx = new OfflineAudioContext(1, SR, SR);
		const strip = buildStrip(ctx, knobs);
		strip.out.connect(ctx.destination);
		const osc = ctx.createOscillator();
		osc.frequency.value = hz;
		osc.connect(strip.nodes.trim);
		osc.start(0);
		const data = (await ctx.startRendering()).getChannelData(0);
		// RMS x sqrt 2 over the settled second half (a whole number of cycles at every
		// centre): a sampled peak under-reads 8 kHz, which has only 6 samples a cycle.
		let sumSq = 0;
		for (let i = data.length / 2; i < data.length; i++) sumSq += data[i] * data[i];
		out.push(Math.sqrt((2 * sumSq) / (data.length / 2)));
	}
	return out;
}

/** The memo: same object while nothing moved, a new one after a knob move, counted computes. */
function memoProbe() {
	const ctx = new OfflineAudioContext(1, 128, SR);
	const knobs = { eq_low: 0.5, eq_mid: 0.5, eq_high: 0.5, filter: 0.5 };
	const { nodes } = buildStrip(ctx, knobs);
	const source = memoWaveGainSource((_deck: number) => ({ strip: nodes, knobs: { ...knobs }, effect: 'filter', crushHighpass: null }));
	const a = source(1);
	const b = source(1);
	knobs.eq_low = 0;
	const c = source(1);
	const d = source(1);
	return { sameWhileStill: a === b, newAfterMove: c !== b, sameAfterMove: c === d, lowAfter: c?.low ?? null };
}

const harness = { gains, measure, memoProbe };
export type WaveEqWebAudioHarness = typeof harness;
(window as unknown as { waveEqHarness: WaveEqWebAudioHarness }).waveEqHarness = harness;
