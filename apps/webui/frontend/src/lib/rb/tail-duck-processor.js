/**
 * Tail-duck sidechain processor (FXTRANS #10285): input 0 is the FX return,
 * input 1 is the keyed low band. The envelope follower matches tail-duck.ts.
 */

/* global AudioWorkletProcessor, registerProcessor, sampleRate */

const TAIL_DUCK_KEY_ENV_PEAK = 0.05;

class TailDuckProcessor extends AudioWorkletProcessor {
	constructor(options) {
		super();
		const settings = (options && options.processorOptions) || {};
		const floor = settings.floor;
		this.attackCoeff = settings.attackCoeff;
		this.releaseCoeff = settings.releaseCoeff;
		if (
			!Number.isFinite(floor) ||
			floor <= 0 ||
			floor > 1 ||
			!Number.isFinite(this.attackCoeff) ||
			!Number.isFinite(this.releaseCoeff)
		) {
			throw new RangeError('tail-duck processor requires floor, attackCoeff and releaseCoeff');
		}
		this.floor = floor;
		this.envelope = 0;
	}

	process(inputs, outputs) {
		const retIn = inputs[0];
		const keyIn = inputs[1];
		const out = outputs[0];
		if (retIn === undefined || out === undefined || out.length === 0) return true;
		const retL = retIn[0];
		const retR = retIn.length > 1 ? retIn[1] : retL;
		const outL = out[0];
		const outR = out.length > 1 ? out[1] : outL;
		const key = keyIn !== undefined && keyIn[0] !== undefined ? keyIn[0] : null;
		const frames = retL !== undefined ? retL.length : 0;
		for (let i = 0; i < frames; i += 1) {
			if (key !== null) {
				const rect = key[i] < 0 ? -key[i] : key[i];
				if (rect > this.envelope) {
					this.envelope = this.attackCoeff * this.envelope + (1 - this.attackCoeff) * rect;
				} else {
					this.envelope *= this.releaseCoeff;
				}
			}
			const depth = this.envelope / TAIL_DUCK_KEY_ENV_PEAK;
			const norm = depth > 1 ? 1 : depth;
			const gain = 1 - (1 - this.floor) * norm;
			const l = retL !== undefined ? retL[i] * gain : 0;
			outL[i] = l;
			if (outR !== outL && retR !== undefined) outR[i] = retR[i] * gain;
		}
		return true;
	}
}

registerProcessor('mdt-tail-duck', TailDuckProcessor);
