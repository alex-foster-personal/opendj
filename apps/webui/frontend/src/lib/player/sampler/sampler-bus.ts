/**
 * The edge sampler's master bus: one sum node per output that every master voice feeds, with an
 * analyser on it so the ui-mirror can report the sampler's own level (agent parity: the master
 * meter does not carry sampler voices, so no agent could check that a tab made sound).
 *
 * Requirements (mini-PRD):
 *   ✔︎ master voices reach the output through one stable sum node per (context, destination)
 *     [if] the same output is asked for twice [then] the same node comes back [else ⛔️ warm voices never re-use]
 *   ✔︎ the bus level is the RMS 0..1 of what the sum node carries, null before any bus exists
 *     [if] no voice has played yet [then] the level is null [else ⛔️]
 */

export interface SamplerBus {
	context: BaseAudioContext;
	destination: AudioNode;
	node: GainNode;
	rms(): number;
}

const ANALYSER_FFT_SIZE = 2048;

/** Build the sum node into `destination` with an analyser tap beside it. */
export function createSamplerBus(context: BaseAudioContext, destination: AudioNode): SamplerBus {
	const node = context.createGain();
	const analyser = context.createAnalyser();
	analyser.fftSize = ANALYSER_FFT_SIZE;
	node.connect(destination);
	node.connect(analyser);
	const buf = new Float32Array(new ArrayBuffer(ANALYSER_FFT_SIZE * 4));
	return {
		context,
		destination,
		node,
		rms: () => {
			analyser.getFloatTimeDomainData(buf);
			let sum = 0;
			for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
			const rms = Math.sqrt(sum / buf.length);
			if (!Number.isFinite(rms)) throw new Error(`sampler bus level is not finite: ${rms}`);
			return rms;
		}
	};
}

/** Keep one bus, rebuilt only when the output (context or destination) changes. */
export function createSamplerBusHolder(build = createSamplerBus): {
	busInto(context: BaseAudioContext, destination: AudioNode): GainNode;
	level(): number | null;
} {
	let bus: SamplerBus | null = null;
	return {
		busInto(context, destination) {
			if (bus === null || bus.context !== context || bus.destination !== destination) {
				bus?.node.disconnect();
				bus = build(context, destination);
			}
			return bus.node;
		},
		level: () => (bus === null ? null : bus.rms())
	};
}

/** The page's one sampler master bus: the engine feeds it, the ui-mirror reads its level. */
export const samplerMasterBus = createSamplerBusHolder();
