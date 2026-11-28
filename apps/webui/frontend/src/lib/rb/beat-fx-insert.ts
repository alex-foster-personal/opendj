/**
 * Beat FX unit graph (issue #9782, spec `fx-fanout-20261108/01-beat-fx.md` section 4.2):
 * per-channel post-fader dry and send nodes, one kernel slot, the wet return on masterGain.
 *
 * ```
 * colorBus -> cue (pre-fader)
 * colorBus -> fader -+-> dry (1.0) -> xf -> masterGain
 *                    +-> send (0.0) -> unitIn -> kernel -> masterGain
 * ```
 *
 * Post-fader send: a fader cut stops new input while the tail rings, and the cue taps the
 * bus before the fader, so the effect is never in the channel cue (DJM-A9 manual p. 56
 * footnotes 1 and 2, mimicked). The wet joins masterGain and nothing reads masterGain back
 * into a send, so no target can feed back. The master target opens every channel's send
 * (no preFxSum node: audio-engine.svelte.ts is at its size cap). Built only when
 * `fx.beat_rack` is on; dry gains are exactly 1 and sends exactly 0 until the unit opens.
 */
import type { DeckId } from './deck-id';
import type { BeatFxTarget } from './beat-fx';
import { BEAT_FX_RAMP_SEC, scheduleGainStep } from './beat-fx-quantize';
import { beatFxTimingMs, type BeatFxUnitState } from './beat-fx-unit';
import { beatFxEffectDef, type BeatFxKernel } from './fx/beat-fx-effects';

export type { BeatFxKernel } from './fx/beat-fx-effects';

export interface BeatFxInsert {
	readonly ctx: BaseAudioContext;
	readonly masterGain: AudioNode;
	/** Sum of the channel sends; the slot's kernel reads it. */
	readonly unitIn: GainNode;
	readonly sends: Map<DeckId, GainNode>;
	readonly drys: Map<DeckId, GainNode>;
	slot: BeatFxSlot | null;
}

interface BeatFxSlot {
	effect: string;
	kernel: BeatFxKernel;
	send: GainNode;
	returnGain: GainNode;
	startedAt: number;
}

let _live: BeatFxInsert | null = null;

// A linear tail fade steps its slope at both ends and can exceed the click
// budget on a loud tail. Sample smoothstep over the same 12 ms instead.
const SLOT_FADE = Array.from({ length: 65 }, (_, i) => {
	const t = i / 64;
	return t * t * (3 - 2 * t);
});

/** The value of the actual piecewise-linear fade, including an interrupted ramp. */
function slotFadeValue(progress: number): number {
	const position = Math.max(0, Math.min(1, progress)) * 64;
	const i = Math.min(63, Math.floor(position));
	return SLOT_FADE[i] + (SLOT_FADE[i + 1] - SLOT_FADE[i]) * (position - i);
}

function scheduleSlotFade(param: AudioParam, from: number, to: number, start: number): void {
	param.cancelScheduledValues(start);
	param.setValueAtTime(from, start);
	for (let i = 1; i < SLOT_FADE.length; i++) {
		param.linearRampToValueAtTime(
			from + (to - from) * SLOT_FADE[i],
			start + (BEAT_FX_RAMP_SEC * i) / 64
		);
	}
}

/** The insert of the graph built last, or null when `fx.beat_rack` was off at build. */
export function liveBeatFxInsert(): BeatFxInsert | null {
	return _live;
}

/** Build the unit's input and slot on `ctx`; it becomes the live insert. */
export function buildBeatFxInsert(ctx: BaseAudioContext, masterGain: AudioNode): BeatFxInsert {
	_live = {
		ctx,
		masterGain,
		unitIn: ctx.createGain(),
		sends: new Map(),
		drys: new Map(),
		slot: null
	};
	return _live;
}

/** Forget the live insert (the graph was built with the flag off). */
export function clearLiveBeatFxInsert(): void {
	_live = null;
}

/** Hang one channel off the unit after its fader; returns the dry node the caller routes on. */
export function wireBeatFxChannel(insert: BeatFxInsert, deck: DeckId, fader: AudioNode): GainNode {
	const dry = insert.ctx.createGain();
	const send = insert.ctx.createGain();
	send.gain.value = 0;
	fader.connect(dry);
	fader.connect(send);
	send.connect(insert.unitIn);
	insert.sends.set(deck, send);
	insert.drys.set(deck, dry);
	return dry;
}

/** Crossfade both the send and the old tail before disposing it on the audio clock. */
export function setBeatFxKernel(
	insert: BeatFxInsert,
	effect: string,
	kernel: BeatFxKernel,
	at = insert.ctx.currentTime
): void {
	const start = Math.max(at, insert.ctx.currentTime);
	const end = start + BEAT_FX_RAMP_SEC;
	const old = insert.slot;
	if (old !== null) {
		// A second swap can interrupt the incoming ramp. Hold its actual value,
		// not the target 1, so rapid selections cannot step the tail.
		const from = slotFadeValue((start - old.startedAt) / BEAT_FX_RAMP_SEC);
		for (const node of [old.send, old.returnGain]) {
			scheduleSlotFade(node.gain, from, 0, start);
		}
		// Wall timers can fire before audio advances (suspended and offline
		// contexts). A silent scheduled source retires only after the fade.
		const retirement = insert.ctx.createConstantSource();
		retirement.onended = () => {
			insert.unitIn.disconnect(old.send);
			old.send.disconnect();
			old.kernel.dispose();
			old.returnGain.disconnect();
			retirement.disconnect();
		};
		retirement.start();
		retirement.stop(end);
	}
	const send = insert.ctx.createGain();
	const returnGain = insert.ctx.createGain();
	for (const node of [send, returnGain]) {
		node.gain.value = 0;
		scheduleSlotFade(node.gain, 0, 1, start);
	}
	insert.unitIn.connect(send);
	send.connect(kernel.input);
	kernel.output.connect(returnGain);
	returnGain.connect(insert.masterGain);
	insert.slot = { effect, kernel, send, returnGain, startedAt: start };
}

/** Whether `target` takes channel `deck` (master takes every channel). */
export function beatFxTargetTakes(target: BeatFxTarget, deck: DeckId): boolean {
	return target === 'master' || target === String(deck);
}

/** Drive the graph from unit state at context time `at`: kernel, timing, depth, then the 12 ms send ramps. */
export function syncBeatFxInsert(insert: BeatFxInsert, state: BeatFxUnitState, at: number): void {
	const start = Math.max(at, insert.ctx.currentTime);
	const open = state.enabled && state.level > 0;
	if (open && insert.slot?.effect !== state.effect) {
		const create = beatFxEffectDef(state.effect).createKernel;
		if (create === undefined)
			throw new TypeError(`beat_fx effect ${state.effect} has no audio kernel`);
		setBeatFxKernel(insert, state.effect, create(insert.ctx), start);
	}
	if (insert.slot !== null) {
		const timingMs = beatFxTimingMs(state);
		if (timingMs !== null) insert.slot.kernel.setTiming(timingMs / 1000, start);
		insert.slot.kernel.setDepth(state.level, start);
	}
	for (const [deck, send] of insert.sends) {
		scheduleGainStep(send.gain, open && beatFxTargetTakes(state.target, deck) ? 1 : 0, start);
	}
}
