/**
 * FDN reverb kernel (FXVERB, issue #9817), as an AudioWorkletProcessor.
 *
 * Plain JS with no imports (a worklet scope cannot resolve them). Every
 * constant arrives in `processorOptions` from `reverb-fdn.ts`, and the
 * coefficient law in `_updateCoefficients` mirrors `reverbFdnLoopCoefficients`
 * there. Change one, change the other: the unit test compares them.
 *
 * Signal path per sample: stereo in -> pre-delay -> input gate (closes on
 * freeze) -> Hadamard column per channel into 8 lines -> each line read is
 * damped by its one-pole (gain = RT60 decay at 500 Hz, RT60 x damping at
 * 4 kHz) -> Householder reflection (v - 2/8 sum v) -> written back with the
 * input. Outputs are two other Hadamard rows of the damped reads, scaled to a
 * unit-energy impulse response, then by `wet`. The output is the wet return
 * only; the host graph keeps the dry.
 *
 * Freeze ramps over `rampSec`: the input gate closes and the loop crossfades
 * from the damped reads to the raw reads, so the loop is lossless (Householder
 * is orthogonal) and the tail holds. `wet` ramps linearly across each quantum.
 * `size` snaps to the size grid and swaps the prime length set (unramped);
 * `predelay` steps by whole samples (unramped).
 *
 * `process()` allocates nothing: every buffer is sized in the constructor.
 */

/* global AudioWorkletProcessor, registerProcessor, sampleRate */

const LINES = 8;
const OPTION_KEYS = [
	'maxPredelaySamples',
	'lowHz',
	'highHz',
	'rampSec',
	'denormalFlush',
	'outputTrim'
];
/** name, default, min, max: mirrors REVERB_FDN_PARAMS in reverb-fdn.ts. */
const PARAMS = [
	['rt60', 2.6, 0.3, 10],
	['size', 1, 0.5, 1.5],
	['predelay', 0.02, 0, 0.1],
	['damping', 0.5, 0.5, 1],
	['wet', 1, 0, 1],
	['freeze', 0, 0, 1]
];

function hadamardSign(row, col) {
	let bits = row & col;
	let sign = 1;
	for (; bits; bits &= bits - 1) sign = -sign;
	return sign;
}

function powerOfTwoAbove(n) {
	let p = 1;
	while (p < n + 1) p <<= 1;
	return p;
}

class ReverbFdnProcessor extends AudioWorkletProcessor {
	static get parameterDescriptors() {
		const rate = 'k-rate';
		return PARAMS.map(([name, defaultValue, minValue, maxValue]) => ({
			name,
			defaultValue,
			minValue,
			maxValue,
			automationRate: rate
		}));
	}

	constructor(options) {
		super();
		const o = options && options.processorOptions;
		if (!o) throw new RangeError('reverb processor needs processorOptions');
		for (const key of OPTION_KEYS) {
			if (!Number.isFinite(o[key])) throw new RangeError(`reverb option ${key} must be finite`);
		}
		const tableOk = Array.isArray(o.sizes) && Array.isArray(o.lengthTable);
		if (!tableOk || o.lengthTable.length !== o.sizes.length * LINES) {
			throw new RangeError(`reverb lengthTable needs ${LINES} lengths per size`);
		}
		this.sizes = Float64Array.from(o.sizes);
		this.lengthTable = Int32Array.from(o.lengthTable);
		const n = powerOfTwoAbove(Math.max(...this.lengthTable));
		this.lineSize = n;
		this.lineMask = n - 1;
		this.lines = new Float32Array(LINES * n);
		const p = powerOfTwoAbove(o.maxPredelaySamples);
		this.preMask = p - 1;
		this.maxPredelay = o.maxPredelaySamples;
		this.preL = new Float32Array(p);
		this.preR = new Float32Array(p);
		this.c1 = Math.cos((2 * Math.PI * o.lowHz) / sampleRate);
		this.c2 = Math.cos((2 * Math.PI * o.highHz) / sampleRate);
		this.flush = o.denormalFlush;
		this.trim = o.outputTrim;
		this.freezeStep = 1 / Math.max(1, Math.round(o.rampSec * sampleRate));
		const norm = 1 / Math.sqrt(LINES);
		// Each channel enters at -3 dB so a mono (L = R) input injects unit energy.
		const inject = norm * Math.SQRT1_2;
		this.inL = new Float64Array(LINES);
		this.inR = new Float64Array(LINES);
		this.outL = new Float64Array(LINES);
		this.outR = new Float64Array(LINES);
		for (let k = 0; k < LINES; k++) {
			this.inL[k] = hadamardSign(1, k) * inject;
			this.inR[k] = hadamardSign(2, k) * inject;
			this.outL[k] = hadamardSign(5, k) * norm;
			this.outR[k] = hadamardSign(6, k) * norm;
		}
		this.len = new Int32Array(LINES);
		this.b = new Float64Array(LINES);
		this.a = new Float64Array(LINES);
		this.lp = new Float64Array(LINES);
		this.v = new Float64Array(LINES);
		this.outputGain = 0;
		this.write = 0;
		this.preWrite = 0;
		this.freezeMix = 0;
		this.wet = -1;
		this.rt60 = -1;
		this.damping = -1;
		this.sizeIndex = -1;
	}

	_updateCoefficients(rt60, damping, sizeIndex) {
		let mean = 0;
		for (let k = 0; k < LINES; k++) {
			const length = this.lengthTable[sizeIndex * LINES + k];
			this.len[k] = length;
			mean += length / LINES;
			const low = Math.pow(10, (-3 * length) / (rt60 * sampleRate));
			const high = Math.pow(10, (-3 * length) / (rt60 * damping * sampleRate));
			const r = (low * low) / (high * high);
			let pole = 0;
			if (r - 1 > 1e-12) {
				const mid = (r * this.c1 - this.c2) / (r - 1);
				pole = mid - Math.sqrt(mid * mid - 1);
			}
			this.a[k] = pole;
			this.b[k] = low * Math.sqrt(1 - 2 * pole * this.c1 + pole * pole);
		}
		const g = Math.pow(10, (-3 * mean) / (rt60 * sampleRate));
		this.outputGain = Math.sqrt(LINES * (1 - g * g)) * this.trim;
		this.rt60 = rt60;
		this.damping = damping;
		this.sizeIndex = sizeIndex;
	}

	process(inputs, outputs, parameters) {
		const input = inputs[0];
		const output = outputs[0];
		const outL = output[0];
		const outR = output.length > 1 ? output[1] : null;
		const srcL = input.length > 0 ? input[0] : null;
		const srcR = input.length > 1 ? input[1] : srcL;
		const rt60 = parameters.rt60[0];
		const damping = parameters.damping[0];
		const sizes = this.sizes;
		let sizeIndex = Math.round((parameters.size[0] - sizes[0]) / (sizes[1] - sizes[0]));
		sizeIndex = Math.max(0, Math.min(sizes.length - 1, sizeIndex));
		if (rt60 !== this.rt60 || damping !== this.damping || sizeIndex !== this.sizeIndex) {
			this._updateCoefficients(rt60, damping, sizeIndex);
		}
		const predelay = Math.min(this.maxPredelay, Math.round(parameters.predelay[0] * sampleRate));
		const freezeTarget = parameters.freeze[0] >= 0.5 ? 1 : 0;
		const frames = outL.length;
		const wetTarget = parameters.wet[0];
		const wetStart = this.wet < 0 ? wetTarget : this.wet;
		const wetStep = (wetTarget - wetStart) / frames;
		// Per-line state and coefficients live in locals for the quantum (no typed-array
		// or property loads in the sample loop); the arithmetic order matches the loop form.
		const lines = this.lines;
		const size = this.lineSize;
		const mask = this.lineMask;
		const preL = this.preL;
		const preR = this.preR;
		const preMask = this.preMask;
		const freezeStep = this.freezeStep;
		const outputGain = this.outputGain;
		const flush = this.flush;
		const reflectScale = 2 / LINES;
		const len0 = this.len[0];
		const len1 = this.len[1];
		const len2 = this.len[2];
		const len3 = this.len[3];
		const len4 = this.len[4];
		const len5 = this.len[5];
		const len6 = this.len[6];
		const len7 = this.len[7];
		const b0 = this.b[0];
		const b1 = this.b[1];
		const b2 = this.b[2];
		const b3 = this.b[3];
		const b4 = this.b[4];
		const b5 = this.b[5];
		const b6 = this.b[6];
		const b7 = this.b[7];
		const a0 = this.a[0];
		const a1 = this.a[1];
		const a2 = this.a[2];
		const a3 = this.a[3];
		const a4 = this.a[4];
		const a5 = this.a[5];
		const a6 = this.a[6];
		const a7 = this.a[7];
		const iL0 = this.inL[0];
		const iL1 = this.inL[1];
		const iL2 = this.inL[2];
		const iL3 = this.inL[3];
		const iL4 = this.inL[4];
		const iL5 = this.inL[5];
		const iL6 = this.inL[6];
		const iL7 = this.inL[7];
		const iR0 = this.inR[0];
		const iR1 = this.inR[1];
		const iR2 = this.inR[2];
		const iR3 = this.inR[3];
		const iR4 = this.inR[4];
		const iR5 = this.inR[5];
		const iR6 = this.inR[6];
		const iR7 = this.inR[7];
		const oL0 = this.outL[0];
		const oL1 = this.outL[1];
		const oL2 = this.outL[2];
		const oL3 = this.outL[3];
		const oL4 = this.outL[4];
		const oL5 = this.outL[5];
		const oL6 = this.outL[6];
		const oL7 = this.outL[7];
		const oR0 = this.outR[0];
		const oR1 = this.outR[1];
		const oR2 = this.outR[2];
		const oR3 = this.outR[3];
		const oR4 = this.outR[4];
		const oR5 = this.outR[5];
		const oR6 = this.outR[6];
		const oR7 = this.outR[7];
		const base0 = 0 * size;
		const base1 = 1 * size;
		const base2 = 2 * size;
		const base3 = 3 * size;
		const base4 = 4 * size;
		const base5 = 5 * size;
		const base6 = 6 * size;
		const base7 = 7 * size;
		let lp0 = this.lp[0];
		let lp1 = this.lp[1];
		let lp2 = this.lp[2];
		let lp3 = this.lp[3];
		let lp4 = this.lp[4];
		let lp5 = this.lp[5];
		let lp6 = this.lp[6];
		let lp7 = this.lp[7];
		let write = this.write;
		let preWrite = this.preWrite;
		let mix = this.freezeMix;
		for (let i = 0; i < frames; i++) {
			if (mix < freezeTarget) mix = Math.min(freezeTarget, mix + freezeStep);
			else if (mix > freezeTarget) mix = Math.max(freezeTarget, mix - freezeStep);
			preL[preWrite] = srcL === null ? 0 : srcL[i];
			preR[preWrite] = srcR === null ? 0 : srcR[i];
			const readPre = (preWrite - predelay) & preMask;
			const gate = 1 - mix;
			const xL = preL[readPre] * gate;
			const xR = preR[readPre] * gate;
			preWrite = (preWrite + 1) & preMask;
			const raw0 = lines[base0 + ((write - len0) & mask)];
			let damped0 = b0 * raw0 + a0 * lp0;
			if (damped0 < flush && damped0 > -flush) damped0 = 0;
			lp0 = damped0;
			const v0 = damped0 + (raw0 - damped0) * mix;
			const raw1 = lines[base1 + ((write - len1) & mask)];
			let damped1 = b1 * raw1 + a1 * lp1;
			if (damped1 < flush && damped1 > -flush) damped1 = 0;
			lp1 = damped1;
			const v1 = damped1 + (raw1 - damped1) * mix;
			const raw2 = lines[base2 + ((write - len2) & mask)];
			let damped2 = b2 * raw2 + a2 * lp2;
			if (damped2 < flush && damped2 > -flush) damped2 = 0;
			lp2 = damped2;
			const v2 = damped2 + (raw2 - damped2) * mix;
			const raw3 = lines[base3 + ((write - len3) & mask)];
			let damped3 = b3 * raw3 + a3 * lp3;
			if (damped3 < flush && damped3 > -flush) damped3 = 0;
			lp3 = damped3;
			const v3 = damped3 + (raw3 - damped3) * mix;
			const raw4 = lines[base4 + ((write - len4) & mask)];
			let damped4 = b4 * raw4 + a4 * lp4;
			if (damped4 < flush && damped4 > -flush) damped4 = 0;
			lp4 = damped4;
			const v4 = damped4 + (raw4 - damped4) * mix;
			const raw5 = lines[base5 + ((write - len5) & mask)];
			let damped5 = b5 * raw5 + a5 * lp5;
			if (damped5 < flush && damped5 > -flush) damped5 = 0;
			lp5 = damped5;
			const v5 = damped5 + (raw5 - damped5) * mix;
			const raw6 = lines[base6 + ((write - len6) & mask)];
			let damped6 = b6 * raw6 + a6 * lp6;
			if (damped6 < flush && damped6 > -flush) damped6 = 0;
			lp6 = damped6;
			const v6 = damped6 + (raw6 - damped6) * mix;
			const raw7 = lines[base7 + ((write - len7) & mask)];
			let damped7 = b7 * raw7 + a7 * lp7;
			if (damped7 < flush && damped7 > -flush) damped7 = 0;
			lp7 = damped7;
			const v7 = damped7 + (raw7 - damped7) * mix;
			const reflect = reflectScale * (v0 + v1 + v2 + v3 + v4 + v5 + v6 + v7);
			const yL =
				oL0 * v0 + oL1 * v1 + oL2 * v2 + oL3 * v3 + oL4 * v4 + oL5 * v5 + oL6 * v6 + oL7 * v7;
			const yR =
				oR0 * v0 + oR1 * v1 + oR2 * v2 + oR3 * v3 + oR4 * v4 + oR5 * v5 + oR6 * v6 + oR7 * v7;
			let next0 = v0 - reflect + iL0 * xL + iR0 * xR;
			if (next0 < flush && next0 > -flush) next0 = 0;
			lines[base0 + write] = next0;
			let next1 = v1 - reflect + iL1 * xL + iR1 * xR;
			if (next1 < flush && next1 > -flush) next1 = 0;
			lines[base1 + write] = next1;
			let next2 = v2 - reflect + iL2 * xL + iR2 * xR;
			if (next2 < flush && next2 > -flush) next2 = 0;
			lines[base2 + write] = next2;
			let next3 = v3 - reflect + iL3 * xL + iR3 * xR;
			if (next3 < flush && next3 > -flush) next3 = 0;
			lines[base3 + write] = next3;
			let next4 = v4 - reflect + iL4 * xL + iR4 * xR;
			if (next4 < flush && next4 > -flush) next4 = 0;
			lines[base4 + write] = next4;
			let next5 = v5 - reflect + iL5 * xL + iR5 * xR;
			if (next5 < flush && next5 > -flush) next5 = 0;
			lines[base5 + write] = next5;
			let next6 = v6 - reflect + iL6 * xL + iR6 * xR;
			if (next6 < flush && next6 > -flush) next6 = 0;
			lines[base6 + write] = next6;
			let next7 = v7 - reflect + iL7 * xL + iR7 * xR;
			if (next7 < flush && next7 > -flush) next7 = 0;
			lines[base7 + write] = next7;
			write = (write + 1) & mask;
			const level = (wetStart + wetStep * (i + 1)) * outputGain;
			outL[i] = yL * level;
			if (outR !== null) outR[i] = yR * level;
		}
		this.lp[0] = lp0;
		this.lp[1] = lp1;
		this.lp[2] = lp2;
		this.lp[3] = lp3;
		this.lp[4] = lp4;
		this.lp[5] = lp5;
		this.lp[6] = lp6;
		this.lp[7] = lp7;
		this.write = write;
		this.preWrite = preWrite;
		this.freezeMix = mix;
		this.wet = wetTarget;
		return true;
	}
}

registerProcessor('mdt-reverb-fdn', ReverbFdnProcessor);
