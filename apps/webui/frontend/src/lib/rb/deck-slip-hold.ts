/**
 * #9970 SLIP on a held hot cue and on pause (rekordbox manual p. 161, mimicked),
 * split from audio-engine.svelte.ts (#8581 size ratchet).
 * Never import audio-engine.svelte.ts or performance-ipc.svelte.ts here.
 *
 * The hidden head is always the engine's one SLIP anchor (slip-anchor.ts);
 * this module only records which gesture owns it and for which loaded track,
 * so a release or resume that arrives after a track load is logged and dropped.
 */
import type { DeckId } from '$lib/player/constants';
import {
	_effectivePresentedScheduleAt,
	presentedSlipAnchor,
	slipTempoBoundariesAfterAnchor,
	type PresentedTransportTimeline
} from '$lib/player/transport/presentation';
import {
	slipAnchorAtProjection,
	slipHiddenPositionWithTempoBoundaries,
	type SlipAnchor,
	type SlipTempoBoundary
} from '$lib/player/transport/slip-anchor';
import type { DeckState } from '$lib/rb/deck-state-types';
import type { HotCueSlot } from '$lib/rb/hot-cue-types';

export type SlipHoldKind = 'hot_cue' | 'pause';

interface SlipHold {
	kind: SlipHoldKind;
	loadGeneration: number;
	slot: HotCueSlot | null;
	/** A pause inside a loop that runs over the hidden head: the resume leaves that loop. */
	exitsLoop: boolean;
}

const _holds: Record<DeckId, SlipHold | null> = { 1: null, 2: null, 3: null, 4: null };

export interface DeckSlipHoldPort {
	deckState(deck: DeckId): DeckState;
	/** Anchor the hidden head where the audible head is at the next schedule instant. */
	anchorSlipAtNextSchedule(deck: DeckId): void;
	/** Anchor at the output-presented engaged loop; false when the deck presents none. */
	anchorSlipAtPresentedLoop(deck: DeckId): boolean;
	clearSlip(deck: DeckId): void;
	abandonRoll(deck: DeckId): void;
	/** Seek a playing deck to the hidden head and clear the anchor (engine `_resumeSlip`). */
	resumeSlip(deck: DeckId): Promise<void>;
	log(message: string): void;
}

export function clearDeckSlipHold(deck: DeckId): void {
	_holds[deck] = null;
}

export function deckSlipHoldKind(deck: DeckId): SlipHoldKind | null {
	return _holds[deck]?.kind ?? null;
}

export function deckSlipHoldQueryFields(deck: DeckId): { slip_hold: SlipHoldKind | null } {
	return { slip_hold: deckSlipHoldKind(deck) };
}

/** Press: true when SLIP took the hold (armed + playing); false means plain hot cue behaviour. */
export function pressSlipHotCue(
	port: Pick<DeckSlipHoldPort, 'deckState' | 'anchorSlipAtNextSchedule'>,
	deck: DeckId,
	slot: HotCueSlot
): boolean {
	const st = port.deckState(deck);
	if (!st.slip_enabled || !st.playing) return false;
	// An active anchor (loop, roll, earlier hold) is the same hidden timeline: keep it.
	if (!st.slip_active) port.anchorSlipAtNextSchedule(deck);
	_holds[deck] = { kind: 'hot_cue', loadGeneration: st.load_generation, slot, exitsLoop: false };
	return true;
}

/** Release: return to the hidden head, or log why the release was ignored. Never throws on a stale release. */
export async function releaseSlipHotCue(
	port: Pick<DeckSlipHoldPort, 'deckState' | 'resumeSlip' | 'log'>,
	deck: DeckId,
	slot: HotCueSlot
): Promise<'returned' | 'ignored'> {
	const st = port.deckState(deck);
	const hold = _holds[deck];
	const ignore = (reason: string): 'ignored' => {
		port.log(`[slip] deck ${deck} hot cue ${slot} release ignored: ${reason}`);
		return 'ignored';
	};
	if (hold === null)
		return ignore('no held hot cue (track reloaded, slip returned or pad never held)');
	if (hold.kind === 'pause')
		return ignore('deck is slip-paused; play resumes from the hidden head');
	if (hold.loadGeneration !== st.load_generation) {
		_holds[deck] = null;
		return ignore(
			`track reloaded since press (generation ${hold.loadGeneration} -> ${st.load_generation})`
		);
	}
	if (hold.slot !== slot) return ignore(`pad ${hold.slot} holds the slip`);
	_holds[deck] = null;
	if (!st.slip_active) return ignore('slip is no longer active');
	if (!st.playing) return ignore('deck is not playing');
	await port.resumeSlip(deck);
	return 'returned';
}

/** Pause under SLIP: the hidden head keeps advancing until the next play. */
export function notePauseHold(
	port: Pick<DeckSlipHoldPort, 'deckState'>,
	deck: DeckId,
	exitsLoop = false
): void {
	_holds[deck] = {
		kind: 'pause',
		loadGeneration: port.deckState(deck).load_generation,
		slot: null,
		exitsLoop
	};
}

/** True when the pause hold on this deck leaves its SLIP loop on resume. Read before `takePauseHold`. */
export function pauseHoldExitsLoop(deck: DeckId): boolean {
	return _holds[deck]?.exitsLoop ?? false;
}

/** Play: true when it should resume from the hidden head. Consumes the pause hold. */
export function takePauseHold(
	port: Pick<DeckSlipHoldPort, 'deckState' | 'log'>,
	deck: DeckId
): boolean {
	const hold = _holds[deck];
	if (hold === null || hold.kind !== 'pause') return false;
	_holds[deck] = null;
	const generation = port.deckState(deck).load_generation;
	if (hold.loadGeneration !== generation) {
		port.log(
			`[slip] deck ${deck} resume ignored: track reloaded since pause (generation ${hold.loadGeneration} -> ${generation})`
		);
		return false;
	}
	return true;
}

/** #9970: the Rust engine has no hidden playhead yet, so both gestures are refused by name. */
export function slipRustRefusal(
	command: { type: string; held?: boolean; playing?: boolean },
	slipEnabled: boolean
): string | null {
	if (command.type === 'hot_cue_trigger' && command.held !== undefined) {
		return 'RUST_ENGINE_UNAVAILABLE: hot_cue_trigger held (SLIP hot cue) is not available with the Rust engine yet - see PARITY-TODO';
	}
	if (command.type === 'play' && command.playing === false && slipEnabled) {
		return 'RUST_ENGINE_UNAVAILABLE: play pause with SLIP (slip pause) is not available with the Rust engine yet - see PARITY-TODO; disarm SLIP to pause';
	}
	return null;
}

/** The SLIP button. Arming outside a presented engaged loop is state-only. */
export async function executeSetSlip(
	port: DeckSlipHoldPort,
	deck: DeckId,
	enabled: boolean
): Promise<void> {
	if (typeof enabled !== 'boolean') throw new TypeError('setSlip: enabled must be boolean');
	port.abandonRoll(deck);
	const st = port.deckState(deck);
	if (enabled) {
		if (!(st.playing && !st.slip_active && port.anchorSlipAtPresentedLoop(deck)))
			st.slip_enabled = true;
		return;
	}
	if (st.slip_active && st.playing) await port.resumeSlip(deck);
	else if (st.slip_active) port.clearSlip(deck); // #9970: disarming while slip-paused keeps the paused position
	st.slip_enabled = false;
}

// ---------------------------------------------------- hidden head on the deck runtime

export interface SlipRuntime {
	slipAnchor: SlipAnchor | null;
	slipTempoBoundaries: SlipTempoBoundary[];
}

export function slipHiddenPositionAt(rt: SlipRuntime, contextTime: number): number {
	if (rt.slipAnchor === null) throw new Error('SLIP hidden position requires an active anchor');
	return slipHiddenPositionWithTempoBoundaries(rt.slipAnchor, rt.slipTempoBoundaries, contextTime);
}

export function recordSlipTempoBoundary(
	rt: SlipRuntime,
	effectiveWhen: number,
	tempoRatio: number
): void {
	if (rt.slipAnchor === null) return;
	rt.slipTempoBoundaries = rt.slipTempoBoundaries.filter(
		(boundary) => boundary.startContextTime < effectiveWhen
	);
	rt.slipTempoBoundaries.push({ startContextTime: effectiveWhen, tempoRatio });
}

// ---------------------------------------------------- engine port

export interface DeckSlipHoldEngineBind {
	deckStates: Record<DeckId, DeckState>;
	futureScheduleTime(deck: DeckId): number;
	projectPositionAt(deck: DeckId, when: number): number;
	tempoAt(deck: DeckId, when: number): number;
	durationSec(deck: DeckId): number;
	activateSlip(deck: DeckId, anchor: SlipAnchor, boundaries?: readonly SlipTempoBoundary[]): void;
	requireLoaded(
		deck: DeckId,
		op: string
	): { rt: { presentation: PresentedTransportTimeline; durationSec: number } };
	clearSlip(deck: DeckId): void;
	abandonRoll(deck: DeckId): void;
	resumeSlip(deck: DeckId): Promise<void>;
	log(message: string): void;
}

export function createDeckSlipHoldPortForAudioEngine(
	bind: DeckSlipHoldEngineBind
): DeckSlipHoldPort {
	return {
		deckState: (deck) => bind.deckStates[deck],
		anchorSlipAtNextSchedule: (deck) => {
			const when = bind.futureScheduleTime(deck);
			bind.activateSlip(
				deck,
				slipAnchorAtProjection(
					when,
					bind.projectPositionAt(deck, when),
					bind.tempoAt(deck, when),
					bind.durationSec(deck)
				)
			);
		},
		anchorSlipAtPresentedLoop: (deck) => {
			const { rt } = bind.requireLoaded(deck, 'setSlip');
			const presentedAt = rt.presentation.last_presentation_context_time_s;
			if (presentedAt === null) {
				throw new Error('SLIP requires output presentation truth before live activation');
			}
			if (_effectivePresentedScheduleAt(rt.presentation, presentedAt)?.loop?.engaged !== true)
				return false;
			const anchor = presentedSlipAnchor(rt.presentation, rt.durationSec);
			bind.deckStates[deck].slip_enabled = true;
			bind.activateSlip(deck, anchor, slipTempoBoundariesAfterAnchor(rt.presentation, anchor));
			return true;
		},
		clearSlip: bind.clearSlip,
		abandonRoll: bind.abandonRoll,
		resumeSlip: bind.resumeSlip,
		log: bind.log
	};
}
