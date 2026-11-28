/**
 * SPACE on the FDN engine (#10078): loads the #9817 reverb FDN worklet once per
 * audio context (the CRUSH pattern) and builds the FDN SPACE voice, matched to the
 * convolver at the same RT60 in decay and in level.
 *
 * The convolver impulse carries `SPACE_IMPULSE_ENERGY_PER_SEC * seconds` of energy,
 * then the graph scales it to the 2.6 s level; the FDN is unit-energy (before
 * damping) at every RT60 then trimmed (reverb-fdn.ts), so one fixed gain matches
 * the two for pink noise at 2.6 s (within 1 dB) and across the RT60 ladder within
 * 1.5 dB (the FDN's damping takes more level at short RT60).
 * tests/unit/reverb-variants.test.mjs measures it.
 */
import { REVERB_FDN_PROCESSOR_NAME, reverbFdnProcessorOptions } from './reverb-fdn';
import { SPACE_DAMPING_RATIO } from './space-impulse';

/** FDN return gain that puts its pink-noise wet energy on the convolver's at 2.6 s (measured 1.957). */
export const SPACE_FDN_LEVEL_MATCH = 1.96;

export const REVERB_FDN_UNAVAILABLE = 'REVERB_FDN_UNAVAILABLE';

export interface ReverbFdnLoad {
	state: 'loading' | 'ready' | 'failed';
	/** Settles (never rejects) once `state` is final. */
	promise: Promise<void>;
	error: string | null;
}

const _loads = new WeakMap<BaseAudioContext, ReverbFdnLoad>();

/** Load the FDN processor module into `ctx`, once per context. A context with no
 * AudioWorklet fails at once; a failure is kept, never retried. */
export function loadReverbFdnWorklet(ctx: BaseAudioContext, moduleUrl: string): ReverbFdnLoad {
	const existing = _loads.get(ctx);
	if (existing !== undefined) return existing;
	const load: ReverbFdnLoad = { state: 'loading', promise: Promise.resolve(), error: null };
	_loads.set(ctx, load);
	if (ctx.audioWorklet === undefined) {
		load.state = 'failed';
		load.error = 'AudioWorklet is unavailable on this audio context';
		return load;
	}
	load.promise = ctx.audioWorklet.addModule(moduleUrl).then(
		() => {
			load.state = 'ready';
		},
		(err: unknown) => {
			load.state = 'failed';
			load.error = err instanceof Error ? err.message : String(err);
		}
	);
	return load;
}

export function reverbFdnLoadState(ctx: BaseAudioContext): ReverbFdnLoad | null {
	return _loads.get(ctx) ?? null;
}

/** Why SPACE cannot switch to the FDN, naming the kernel. */
export function reverbFdnRefusal(error: string): string {
	return `${REVERB_FDN_UNAVAILABLE}: SPACE engine FDN needs the reverb FDN kernel (${REVERB_FDN_PROCESSOR_NAME}, #9817), which is not loaded: ${error}; SPACE stays on the convolver`;
}

/** The FDN params SPACE runs at RT60 `seconds`: no pre-delay (the convolver has none), the convolver's damping. */
export function spaceFdnParams(seconds: number): Record<string, number> {
	return { rt60: seconds, size: 1, predelay: 0, damping: SPACE_DAMPING_RATIO, wet: 1, freeze: 0 };
}

/** One FDN worklet node at RT60 `seconds` (the worklet module must be loaded on `ctx`). */
export function createSpaceFdnNode(ctx: BaseAudioContext, seconds: number): AudioWorkletNode {
	const node = new AudioWorkletNode(ctx, REVERB_FDN_PROCESSOR_NAME, {
		numberOfInputs: 1,
		numberOfOutputs: 1,
		outputChannelCount: [2],
		channelCount: 2,
		channelCountMode: 'explicit',
		channelInterpretation: 'speakers',
		processorOptions: reverbFdnProcessorOptions(ctx.sampleRate)
	});
	for (const [name, value] of Object.entries(spaceFdnParams(seconds))) {
		const param = node.parameters.get(name);
		if (param === undefined) throw new Error(`${REVERB_FDN_PROCESSOR_NAME} has no param ${name}`);
		param.value = value;
	}
	return node;
}
