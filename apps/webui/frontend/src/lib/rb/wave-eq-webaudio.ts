/**
 * WAVE-EQ-16447: per-deck waveform band gains for the Web Audio engine, read
 * from the deck's own BiquadFilterNodes with `getFrequencyResponse()`.
 *
 * The Rust engine reports `wave_gains` on its state feed
 * (`apps/audio-engine/src/wave_gains.rs`); the Web Audio engine has no feed,
 * so this asks the browser's own biquad maths instead. For each band centre
 * (100 Hz, 1 kHz, 8 kHz, the Rust engine's centres) it multiplies the EQ
 * cascade's magnitudes and the magnitude of the FILTER / CRUSH branch sum,
 * exactly the shape the channel strip plays.
 *
 * Probes, not the live nodes: a knob move ramps the live AudioParams over
 * about 10 ms, and `getFrequencyResponse()` reads a param's current value, so
 * reading the live node on the knob event would draw the previous position.
 * Each probe is one unconnected BiquadFilterNode on the deck's own context,
 * given the live node's type and Q and the knob's TARGET frequency or gain
 * (the same `eqDbFromKnob` / `colorFxTargets` / `crushTargets` laws the engine
 * drives), so the drawing lands with the knob, not 10 ms behind it.
 *
 * Color FX: FILTER and CRUSH's high-pass are frequency shapes and are
 * included. SPACE and ECHO add a wet copy beside an untouched dry path, and
 * CRUSH's bit and rate reduction is not a frequency response, so those leave
 * the bands as they are.
 */
import { eqDbFromKnob } from '$lib/player/constants';
import { colorFxTargets, type ColorFxEffect } from './color-fx';
import { CRUSH_PARAMETER_NOMINAL, crushTargets } from './color-fx-crush';
import type { BandGains } from './wave-eq-gains.svelte';

/** Representative frequency of each ANLZ band, low / mid / high (mirrors WAVE_BAND_CENTRES_HZ in wave_gains.rs). */
export const WAVE_BAND_CENTRES_HZ: readonly [number, number, number] = [100, 1000, 8000];

/** The deck channel nodes whose shape the bands follow (a DeckChannelNodes satisfies it). */
export interface WaveGainStrip {
	readonly low: BiquadFilterNode;
	readonly mid: BiquadFilterNode;
	readonly high: BiquadFilterNode;
	readonly filterLp: BiquadFilterNode;
	readonly filterHp: BiquadFilterNode;
	readonly filterLp2: BiquadFilterNode | null;
	readonly filterHp2: BiquadFilterNode | null;
}

/** The knob positions (0..1, 0.5 centre) the engine is driving the strip to. */
export interface WaveGainKnobs {
	readonly eq_low: number;
	readonly eq_mid: number;
	readonly eq_high: number;
	readonly filter: number;
}

export interface WaveGainInputs {
	readonly strip: WaveGainStrip;
	readonly knobs: WaveGainKnobs;
	readonly effect: ColorFxEffect;
	/** CRUSH's wet high-pass while CRUSH is spliced and healthy on this channel, else null (the channel then plays dry). */
	readonly crushHighpass: BiquadFilterNode | null;
}

//----------------------------------------------------------------------------- complex response

type Complex = [number, number];
const _freqs = Float32Array.from(WAVE_BAND_CENTRES_HZ);
const _mag = new Float32Array(3);
const _phase = new Float32Array(3);
const _probes = new WeakMap<BaseAudioContext, BiquadFilterNode>();

function _probeFor(ctx: BaseAudioContext): BiquadFilterNode {
	let probe = _probes.get(ctx);
	if (probe === undefined) {
		probe = ctx.createBiquadFilter();
		_probes.set(ctx, probe);
	}
	return probe;
}

/** Complex response at the three band centres of a biquad shaped like `live` with frequency `hz` and gain `db`. */
function _response(live: BiquadFilterNode, hz: number, db: number): Complex[] {
	const probe = _probeFor(live.context);
	probe.type = live.type;
	probe.Q.value = live.Q.value;
	probe.detune.value = 0;
	probe.frequency.value = hz;
	probe.gain.value = db;
	probe.getFrequencyResponse(_freqs, _mag, _phase);
	return [0, 1, 2].map((i): Complex => {
		if (!Number.isFinite(_mag[i]) || !Number.isFinite(_phase[i])) {
			throw new Error(
				`getFrequencyResponse returned a non-finite value for a ${live.type} at ${hz} Hz`
			);
		}
		return [_mag[i] * Math.cos(_phase[i]), _mag[i] * Math.sin(_phase[i])];
	});
}

const _mul = (a: Complex, b: Complex): Complex => [
	a[0] * b[0] - a[1] * b[1],
	a[0] * b[1] + a[1] * b[0]
];
const _abs = (a: Complex): number => Math.hypot(a[0], a[1]);

/** One FILTER side: its first section, times its second at 24 dB/oct. */
function _side(first: BiquadFilterNode, second: BiquadFilterNode | null, hz: number): Complex[] {
	const a = _response(first, hz, 0);
	if (second === null) return a;
	const b = _response(second, hz, 0);
	return a.map((v, i) => _mul(v, b[i]));
}

//----------------------------------------------------------------------------- gains

/** Linear gain of each ANLZ band through the strip at its knob targets. Throws on a knob outside 0..1. */
export function webAudioBandGains(inputs: WaveGainInputs): BandGains {
	const { strip, knobs, effect } = inputs;
	const eq = [
		_response(strip.low, strip.low.frequency.value, eqDbFromKnob(knobs.eq_low)),
		_response(strip.mid, strip.mid.frequency.value, eqDbFromKnob(knobs.eq_mid)),
		_response(strip.high, strip.high.frequency.value, eqDbFromKnob(knobs.eq_high))
	];
	const f = colorFxTargets(effect, knobs.filter, false).filter;
	const lp = _side(strip.filterLp, strip.filterLp2, f.lpHz);
	const hp = _side(strip.filterHp, strip.filterHp2, f.hpHz);
	// CRUSH owns filterDry while it plays (applyCrushTargets): dry = 1 - wet, wet through its high-pass.
	const crush =
		effect === 'crush' && inputs.crushHighpass !== null
			? crushTargets(knobs.filter, CRUSH_PARAMETER_NOMINAL)
			: null;
	const crushResp =
		crush === null || inputs.crushHighpass === null
			? null
			: _response(inputs.crushHighpass, crush.hpHz, 0);
	const dry = crush === null ? f.dryGain : 1 - crush.wet;
	const gains = [0, 1, 2].map((i) => {
		const eqMag = _abs(eq[0][i]) * _abs(eq[1][i]) * _abs(eq[2][i]);
		let re = dry + f.lpWetGain * lp[i][0] + f.hpWetGain * hp[i][0];
		let im = f.lpWetGain * lp[i][1] + f.hpWetGain * hp[i][1];
		if (crush !== null && crushResp !== null) {
			re += crush.wet * crushResp[i][0];
			im += crush.wet * crushResp[i][1];
		}
		return eqMag * Math.hypot(re, im);
	});
	return Object.freeze({ low: gains[0], mid: gains[1], high: gains[2] });
}

/**
 * Wrap a per-deck input reader so gains are recomputed only when an input
 * changed (a knob, the effect, the strip after a graph rebuild, or a Q), and
 * the same frozen object comes back otherwise, so painters can compare by
 * identity. Reading the knobs inside `read` is what subscribes a Svelte
 * effect to them.
 */
export function memoWaveGainSource<D extends number>(
	read: (deck: D) => WaveGainInputs | null
): (deck: D) => BandGains | null {
	const cache = new Map<
		D,
		{ strip: WaveGainStrip; crush: BiquadFilterNode | null; key: string; gains: BandGains }
	>();
	return (deck) => {
		const inputs = read(deck);
		if (inputs === null) {
			cache.delete(deck);
			return null;
		}
		const { strip, knobs } = inputs;
		const qs = [strip.filterLp.Q.value, strip.filterHp.Q.value, inputs.crushHighpass?.Q.value ?? 0];
		const key = `${knobs.eq_low}|${knobs.eq_mid}|${knobs.eq_high}|${knobs.filter}|${inputs.effect}|${qs.join('|')}`;
		const hit = cache.get(deck);
		if (
			hit !== undefined &&
			hit.strip === strip &&
			hit.crush === inputs.crushHighpass &&
			hit.key === key
		)
			return hit.gains;
		const gains = webAudioBandGains(inputs);
		cache.set(deck, { strip, crush: inputs.crushHighpass, key, gains });
		return gains;
	};
}
