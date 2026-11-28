/**
 * PERFMODE-16526: leaving Gig for Library hands the master deck's track to
 * the light player with no gap and no click.
 *
 * The light player adopts the deck's already-decoded AudioBuffer, so nothing
 * is fetched or decoded again. Both contexts are mapped through their output
 * timestamps to one handover instant T (HANDOVER_LEAD_MS ahead). At T the
 * light player starts at the deck's scheduled position and tempo, and an
 * equal-gain crossfade runs over HANDOVER_FADE_MS: the Gig master fades
 * out and the light player fades in. After the fade the decks pause and the
 * master returns to its level, so a return inside the grace finds the mixer
 * as it was left.
 *
 * When the seamless path cannot run (no decoded mix buffer, as with
 * stems-only or streaming playback; a deck routed to an external output;
 * no output clock), the decks pause at once and Library starts the track
 * the old way (fetch and decode). The reason is reported, never swallowed.
 */
import type { PreviewContext } from '$lib/library/library-preview-player';
import {
	equalGainCurves,
	HANDOVER_FADE_MS,
	HANDOVER_LEAD_MS,
	mapContextTime,
	readOutputStamp
} from '$lib/player/light-handover';
import { lightPlayer } from '$lib/player/light-player.svelte';
import {
	deckAudioClockPositionMs,
	deckMasterAtContextSec,
	deckMixBuffer,
	getDeckState,
	isDeckExternallyRouted,
	masterMixTapPoint
} from '$lib/rb/audio-engine.svelte';
import type { CarryDeckRead } from '$lib/rb/gig-carry';
import type { GigCarry } from '$lib/rb/gig-engine-park';

/** A deck as the carry policy reads it, from the engine (Gig and Practice). */
export function readEngineCarryDeck(deck: 1 | 2 | 3 | 4): CarryDeckRead {
	const state = getDeckState(deck);
	return {
		stable_id: state.stable_id,
		playing: state.playing,
		is_master: state.is_master,
		position_ms: state.position_ms,
		duration_ms: state.duration_ms
	};
}

/** What the last handover did, for the agent probe and the cost harness. */
export interface LightHandoverRecord {
	path: 'seamless' | 'fallback';
	reason: string | null;
	gig_handover_context_sec: number | null;
	light_start_context_sec: number | null;
	offset_ms: number | null;
	rate: number | null;
	fade_ms: number;
}

declare global {
	interface Window {
		/** Agent probe: what the last Gig to Library handover did. */
		musicDjToolsLightHandover?: { version: 1; read_last(): LightHandoverRecord | null };
	}
}

let _last: LightHandoverRecord | null = null;

export function readLastLightHandover(): LightHandoverRecord | null {
	return _last;
}

function _record(record: LightHandoverRecord): LightHandoverRecord {
	_last = record;
	if (typeof window !== 'undefined' && window.musicDjToolsLightHandover === undefined) {
		window.musicDjToolsLightHandover = { version: 1, read_last: readLastLightHandover };
	}
	return record;
}

function _fallback(reason: string): LightHandoverRecord {
	return {
		path: 'fallback',
		reason,
		gig_handover_context_sec: null,
		light_start_context_sec: null,
		offset_ms: null,
		rate: null,
		fade_ms: HANDOVER_FADE_MS
	};
}

/** Why this carry cannot hand over seamlessly, or null when it can. */
function _refusal(carry: GigCarry): string | null {
	if (isDeckExternallyRouted(carry.deck))
		return `deck ${carry.deck} plays through an external output`;
	if (deckMixBuffer(carry.deck) === null)
		return `deck ${carry.deck} has no decoded mix to hand over`;
	if (masterMixTapPoint(false) === null) return 'the Gig audio graph is gone';
	return null;
}

/**
 * Hand `carry` to the light player. `pauseDecks` pauses every playing deck
 * and settles when they are paused. `reportError` names a fallback.
 */
export async function handOverMasterToLightPlayer(
	carry: GigCarry,
	pauseDecks: () => Promise<void>,
	reportError: (message: string) => void
): Promise<LightHandoverRecord> {
	const refusal = _refusal(carry);
	if (refusal !== null) {
		await pauseDecks();
		reportError(`Light player handover: ${refusal}, so the track restarts from its file`);
		return _record(_fallback(refusal));
	}
	const buffer = deckMixBuffer(carry.deck) as AudioBuffer;
	const tap = masterMixTapPoint(false) as { context: AudioContext; node: GainNode };
	const gigCtx = tap.context;
	const master = tap.node.gain;
	const level = master.value;
	const { fadeOut, fadeIn } = equalGainCurves();
	const fadeSec = HANDOVER_FADE_MS / 1000;
	let gigAtSec = 0;
	try {
		const plan = await lightPlayer.adopt({
			stable_id: carry.stable_id,
			buffer,
			fadeIn,
			fadeSec,
			schedule: (lightCtx: PreviewContext) => {
				const gigStamp = readOutputStamp('Gig audio', gigCtx.getOutputTimestamp());
				const lightStamp = readOutputStamp('light player', lightCtx.getOutputTimestamp?.() ?? {});
				gigAtSec = gigCtx.currentTime + HANDOVER_LEAD_MS / 1000;
				const lightAtSec = mapContextTime(gigStamp, lightStamp, gigAtSec);
				if (lightAtSec <= lightCtx.currentTime) {
					throw new Error('light player cannot reach the handover instant');
				}
				const at = deckMasterAtContextSec(carry.deck, gigAtSec);
				master.cancelAndHoldAtTime(gigAtSec);
				master.setValueCurveAtTime(
					fadeOut.map((v) => v * level),
					gigAtSec,
					fadeSec
				);
				return { whenSec: lightAtSec, offsetSec: at.positionSec, rate: at.tempoRatio };
			}
		});
		if (plan === null) {
			await pauseDecks();
			return _record(_fallback('a newer preview took the light player'));
		}
		const fadeDoneMs = (gigAtSec + fadeSec - gigCtx.currentTime) * 1000 + 20;
		await new Promise<void>((resolve) => setTimeout(resolve, Math.max(0, fadeDoneMs)));
		await pauseDecks();
		master.cancelScheduledValues(0);
		master.setValueAtTime(level, gigCtx.currentTime);
		return _record({
			path: 'seamless',
			reason: null,
			gig_handover_context_sec: gigAtSec,
			light_start_context_sec: plan.whenSec,
			offset_ms: plan.offsetSec * 1000,
			rate: plan.rate,
			fade_ms: HANDOVER_FADE_MS
		});
	} catch (error) {
		const reason = error instanceof Error ? error.message : String(error);
		const roomMs = deckAudioClockPositionMs(carry.deck);
		lightPlayer.stop();
		await pauseDecks();
		master.cancelScheduledValues(0);
		master.setValueAtTime(level, gigCtx.currentTime);
		reportError(`Light player handover: ${reason}, so the track restarts from its file`);
		// Library may already have mounted and left the carry to this handover.
		void lightPlayer.play(carry.stable_id, Math.min(1, roomMs / carry.duration_ms));
		return _record(_fallback(reason));
	}
}
