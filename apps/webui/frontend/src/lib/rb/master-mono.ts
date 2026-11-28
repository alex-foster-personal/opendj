/**
 * Master MONO / STEREO (issue #10095): club mixers sum left and right before the master output
 * for a mono PA or a single powered speaker (mimicked, DJM-V10 operating instructions, master
 * section, https://www.adorama.com/col/productManuals/PIDJMV10LF.pdf). Sum law: each output
 * channel = 0.5 L + 0.5 R.
 *
 * One stage after the master gain, built once: a splitter, four gains (L to L, L to R, R to L,
 * R to R) and a merger. STEREO is the identity (1, 0, 0, 1); MONO is 0.5 on every path, a single
 * stage. Only the speaker paths take the stage's output; the cue bus, the practice cue blend and
 * the split-cable path tap the master gain upstream, so the headphones stay stereo.
 *
 * The engine registers its applier here (`registerMasterMonoApplier`), so the setting row and the
 * command reach the live stage without the prefs module importing the engine.
 */

/** Ramp time constant for a switch (the house 10 ms smoothing), so flipping never clicks. */
export const MASTER_MONO_RAMP_SEC = 0.01;

export interface MasterMonoGains {
	ll: number;
	lr: number;
	rl: number;
	rr: number;
}

/** The four L/R to L/R gains for a state: identity for STEREO, 0.5 on every path for MONO. */
export function masterMonoGains(mono: boolean): MasterMonoGains {
	return mono ? { ll: 0.5, lr: 0.5, rl: 0.5, rr: 0.5 } : { ll: 1, lr: 0, rl: 0, rr: 1 };
}

export interface MasterMonoStage {
	output: AudioNode;
	ll: GainNode;
	lr: GainNode;
	rl: GainNode;
	rr: GainNode;
	nodes: AudioNode[];
}

type StageContext = Pick<
	BaseAudioContext,
	'createGain' | 'createChannelSplitter' | 'createChannelMerger'
>;

/** Build the stage fed from `source`, starting at `mono`. */
export function buildMasterMonoStage(
	ctx: StageContext,
	source: AudioNode,
	mono: boolean
): MasterMonoStage {
	const splitter = ctx.createChannelSplitter(2);
	const merger = ctx.createChannelMerger(2);
	const g = masterMonoGains(mono);
	const gain = (value: number): GainNode => {
		const node = ctx.createGain();
		node.gain.value = value;
		return node;
	};
	const ll = gain(g.ll);
	const lr = gain(g.lr);
	const rl = gain(g.rl);
	const rr = gain(g.rr);
	source.connect(splitter);
	splitter.connect(ll, 0);
	splitter.connect(lr, 0);
	splitter.connect(rl, 1);
	splitter.connect(rr, 1);
	ll.connect(merger, 0, 0);
	rl.connect(merger, 0, 0);
	lr.connect(merger, 0, 1);
	rr.connect(merger, 0, 1);
	return { output: merger, ll, lr, rl, rr, nodes: [splitter, ll, lr, rl, rr, merger] };
}

/** Ramp the stage to `mono` from context time `now`. */
export function applyMasterMono(stage: MasterMonoStage, mono: boolean, now: number): void {
	const g = masterMonoGains(mono);
	for (const [node, value] of [
		[stage.ll, g.ll],
		[stage.lr, g.lr],
		[stage.rl, g.rl],
		[stage.rr, g.rr]
	] as const) {
		node.gain.cancelScheduledValues(now);
		node.gain.setTargetAtTime(value, now, MASTER_MONO_RAMP_SEC);
	}
}

let _applier: ((mono: boolean) => void) | null = null;

/** The engine's live stage applier; null unplugs it (graph teardown). */
export function registerMasterMonoApplier(applier: ((mono: boolean) => void) | null): void {
	_applier = applier;
}

/** A setting or command changed MASTER MONO: drive the live stage, if one is built. */
export function announceMasterMono(mono: boolean): void {
	_applier?.(mono);
}
