/**
 * Live tail-duck graph splice: echo return through a worklet keyed from post-fader low band.
 */
import tailDuckProcessorModuleUrl from '$lib/rb/tail-duck-processor.js?url';

import {
	TAIL_DUCK_ATTACK_SEC,
	TAIL_DUCK_KEY_LP_HZ,
	TAIL_DUCK_RELEASE_SEC,
	tailDuckGainFromDb
} from './tail-duck';

const TAIL_DUCK_PROCESSOR_NAME = 'mdt-tail-duck';

const _moduleByContext = new WeakMap<BaseAudioContext, Promise<void>>();

export async function ensureTailDuckWorklet(ctx: BaseAudioContext): Promise<void> {
	if (ctx.audioWorklet === undefined) {
		throw new Error('tail duck requires AudioWorklet');
	}
	let pending = _moduleByContext.get(ctx);
	if (pending === undefined) {
		pending = ctx.audioWorklet.addModule(tailDuckProcessorModuleUrl);
		_moduleByContext.set(ctx, pending);
	}
	await pending;
}

export interface TailDuckSidechain {
	processor: AudioWorkletNode;
	keyFilter: BiquadFilterNode;
	depthDb: number;
	dispose(): void;
}

/**
 * Insert a keyed duck on `returnNode` into each `destination`, keyed from `keySource`
 * (typically the incoming deck fader) through a 150 Hz lowpass.
 */
export async function attachTailDuckSidechain(
	ctx: BaseAudioContext,
	depthDb: number,
	keySource: AudioNode,
	returnNode: AudioNode,
	destinations: readonly AudioNode[]
): Promise<TailDuckSidechain | null> {
	if (depthDb <= 0) return null;
	await ensureTailDuckWorklet(ctx);
	const floor = tailDuckGainFromDb(depthDb);
	const attackCoeff = Math.exp(-1 / (TAIL_DUCK_ATTACK_SEC * ctx.sampleRate));
	const releaseCoeff = Math.exp(-1 / (TAIL_DUCK_RELEASE_SEC * ctx.sampleRate));
	const keyFilter = ctx.createBiquadFilter();
	keyFilter.type = 'lowpass';
	keyFilter.frequency.value = TAIL_DUCK_KEY_LP_HZ;
	keyFilter.Q.value = 0.707;
	keySource.connect(keyFilter);

	const processor = new AudioWorkletNode(ctx, TAIL_DUCK_PROCESSOR_NAME, {
		numberOfInputs: 2,
		numberOfOutputs: 1,
		outputChannelCount: [2],
		processorOptions: { floor, attackCoeff, releaseCoeff }
	});

	returnNode.disconnect();
	returnNode.connect(processor, 0, 0);
	keyFilter.connect(processor, 0, 1);
	for (const destination of destinations) {
		processor.connect(destination);
	}

	return {
		processor,
		keyFilter,
		depthDb,
		dispose() {
			try {
				returnNode.disconnect(processor);
			} catch {
				/* */
			}
			try {
				keyFilter.disconnect(processor);
			} catch {
				/* */
			}
			processor.disconnect();
			try {
				keySource.disconnect(keyFilter);
			} catch {
				/* */
			}
			keyFilter.disconnect();
			for (const destination of destinations) {
				returnNode.connect(destination);
			}
		}
	};
}
