/**
 * Shared booth, rebuilding the decks after a page (re)install (slice S2c, ledger node
 * `booth-mirror`). The ENGINE keeps the booth across a page reload (contract v3: "a page reload
 * does NOT change the epoch; the page re-subscribes and gets a snapshot"); the page's decks are
 * gone. This module turns what the engine's snapshot carries (every committed op of the epoch,
 * the newest control per (unit, ctl) of either side, the newest position sample per deck) into
 * the commands that put each deck back: the resolved track, its loop, its controls, its position
 * at a Link time, playing or not. Pure planning; `booth-mirror.svelte.ts` runs the commands
 * through the click's dispatcher, once, before any live event, and drops live ops the catch-up
 * already reflects (by seq).
 *
 * Requirements:
 *   ✔︎ B2BBOOTH-100 a page reload mid-booth rebuilds every deck from the engine's snapshot, once.
 *     [if] the log loaded deck 2 and played it [then] deck 2 is loaded and plays from the extrapolated position
 *     [if] a position sample is newer than the deck's last positioned op [then] the sample places the deck
 *     [if] a deck was loaded and nothing positioned it since [then] it stays at the load position, paused
 *     [if] the deck is already loaded on this page within the seek band [then] no load and no seek (a reinstall never restarts a deck)
 *   ✔︎ B2BBOOTH-101 the rebuild's position follows the deck's loop and a scheduled start.
 *     [if] the extrapolated position passes the loop's out point [then] it wraps inside the loop
 *     [if] the anchor is a play scheduled in the future [then] the position is the anchor's, not before it
 */

import { DECK_IDS } from '$lib/player/constants';
import type { DeckId } from '$lib/rb/deck-slots';
import type { PerformanceCommand } from '$lib/rb/performance-ipc.svelte';

import { BOOTH_FRAME_RATE, boothFramesToMs } from './booth-display';
import type { BoothControl, BoothOp, BoothPosition, BoothSide, BoothTrack } from './booth-protocol';

/** A loaded deck within this many ms of its rebuilt position is left where it is (the position
 * lock's own seek band: anything closer is the lock's job on the control laptop). */
export const BOOTH_REBUILD_POS_TOLERANCE_MS = 40;

/** What the engine's snapshot gives a (re)installing mirror (`BoothMirrorFeed.catchUp`). */
export interface BoothCatchUp {
	/** The highest committed seq the catch-up reflects: a live op at or below it is already in it. */
	seq: number;
	/** Every committed op of the epoch so far, in seq order. */
	ops: readonly { seq: number; op: BoothOp; by: BoothSide }[];
	/** The engine's newest control per (unit, ctl), from EITHER side (this laptop's own included:
	 * a reloaded page lost the values its own DJ set too). */
	controls: readonly BoothControl[];
	/** The newest position sample per deck, on this laptop's Link clock. */
	positions: readonly BoothPosition[];
	/** This laptop's side, or null before the engine names it. */
	side: BoothSide | null;
}

export interface BoothLoopFrames {
	in: number;
	out: number;
}

/** One deck as the committed log leaves it. */
export interface BoothDeckFold {
	track: BoothTrack | null;
	playing: boolean;
	loop: BoothLoopFrames | null;
	/** The last positioned op (play, pause, cue, seek, hot cue, loop) since the load, or null. */
	anchor: { pos_frames: number; at_link_us: number } | null;
}

/** Where a deck is at a Link time, and at what rate. */
export interface BoothRebuildAnchor {
	pos_frames: number;
	at_link_us: number;
	rate: number;
	playing: boolean;
	source: 'sample' | 'op';
}

function _emptyFold(): BoothDeckFold {
	return { track: null, playing: false, loop: null, anchor: null };
}

function _emptyFolds(): Record<DeckId, BoothDeckFold> {
	return { 1: _emptyFold(), 2: _emptyFold(), 3: _emptyFold(), 4: _emptyFold() };
}

/** Fold the epoch's committed ops into each deck's track, loop, transport and last position. */
export function foldBoothDecks(
	ops: readonly { seq: number; op: BoothOp }[]
): Record<DeckId, BoothDeckFold> {
	let folds = _emptyFolds();
	for (const { op } of ops) {
		switch (op.op) {
			case 'load':
				folds[op.deck] = { track: op.track, playing: false, loop: null, anchor: null };
				break;
			case 'play':
			case 'pause':
			case 'cue': {
				const fold = folds[op.deck];
				fold.playing = op.op === 'play';
				fold.anchor = { pos_frames: op.pos_frames, at_link_us: op.at_link_us };
				break;
			}
			case 'seek':
			case 'hotcue':
				folds[op.deck].anchor = { pos_frames: op.pos_frames, at_link_us: op.at_link_us };
				break;
			case 'loop': {
				const fold = folds[op.deck];
				fold.loop = { in: op.loop.in, out: op.loop.out };
				fold.anchor = { pos_frames: op.pos_frames, at_link_us: op.at_link_us };
				break;
			}
			case 'loop_off':
				folds[op.deck].loop = null;
				break;
			case 'end':
				folds = _emptyFolds();
				break;
			case 'grab':
			case 'yield':
			case 'refuse':
			case 'release':
			case 'locked':
			case 'onair':
			case 'setting':
			case 'ready': // B2BBOOTH-124: a readiness report changes no deck's track, position or loop
				break;
			default: {
				const _exhaustive: never = op;
				throw new Error(`booth rebuild: unhandled op ${JSON.stringify(_exhaustive)}`);
			}
		}
	}
	return folds;
}

/** The newest `tempo` control for a deck (the rate an op anchor plays at), or null. */
export function deckTempo(controls: readonly BoothControl[], deck: DeckId): number | null {
	const found = controls.find((c) => c.unit === `deck:${deck}` && c.ctl === 'tempo');
	return found === undefined ? null : found.value;
}

/** Where the deck was, at a Link time: the newest position sample when it is at least as new as
 * the last positioned op (the audio laptop's sample is what the room heard), else that op. A deck
 * with no positioned op since its load sits at the load position: no sample can be trusted for it
 * (a sample carries no track identity, so an older track's sample would place the new one). */
export function rebuildAnchor(
	fold: BoothDeckFold,
	sample: BoothPosition | undefined,
	tempo: number | null
): BoothRebuildAnchor | null {
	if (fold.track === null || fold.anchor === null) return null;
	if (
		sample !== undefined &&
		sample.clock !== 'unknown' &&
		sample.at_link_us >= fold.anchor.at_link_us
	) {
		return {
			pos_frames: sample.pos_frames,
			at_link_us: sample.at_link_us,
			rate: sample.rate,
			playing: sample.rate !== 0,
			source: 'sample'
		};
	}
	return {
		...fold.anchor,
		rate: fold.playing ? (tempo ?? 1) : 0,
		playing: fold.playing,
		source: 'op'
	};
}

/** The anchor's position at Link time `atLinkUs`, in frames: extrapolated at its rate while
 * playing (never before a scheduled start), wrapped inside an active loop. */
export function rebuildTargetFrames(
	anchor: BoothRebuildAnchor,
	loop: BoothLoopFrames | null,
	atLinkUs: number
): number {
	if (!anchor.playing) return anchor.pos_frames;
	const elapsedUs = Math.max(0, atLinkUs - anchor.at_link_us);
	const frames = anchor.pos_frames + (elapsedUs / 1e6) * BOOTH_FRAME_RATE * anchor.rate;
	if (loop === null || loop.out <= loop.in || anchor.pos_frames >= loop.out || frames < loop.out)
		return frames;
	return loop.in + ((frames - loop.in) % (loop.out - loop.in));
}

/** The load half of a deck's rebuild: nothing when this page already holds the resolved track. */
export function planDeckLoad(
	deck: DeckId,
	stableId: string,
	currentStableId: string | null
): PerformanceCommand[] {
	return currentStableId === stableId ? [] : [{ type: 'load', deck, stable_id: stableId }];
}

export interface BoothDeckNow {
	/** Whether this page held the track before the rebuild (no load was needed). */
	wasLoaded: boolean;
	positionMs: number;
	playing: boolean;
}

/** The position half, planned at the moment it runs (`atLinkUs` is now plus the seek's lead): the
 * loop of a freshly loaded deck, a seek when it is off by more than the seek band (or freshly
 * loaded), then play or pause to match. */
export function planDeckPosition(
	deck: DeckId,
	fold: BoothDeckFold,
	anchor: BoothRebuildAnchor | null,
	now: BoothDeckNow,
	atLinkUs: number
): PerformanceCommand[] {
	const commands: PerformanceCommand[] = [];
	if (fold.loop !== null && !now.wasLoaded)
		commands.push({
			type: 'loop',
			deck,
			loop: { in_ms: boothFramesToMs(fold.loop.in), out_ms: boothFramesToMs(fold.loop.out) }
		});
	if (anchor !== null) {
		const targetMs = boothFramesToMs(rebuildTargetFrames(anchor, fold.loop, atLinkUs));
		if (!now.wasLoaded || Math.abs(now.positionMs - targetMs) > BOOTH_REBUILD_POS_TOLERANCE_MS)
			commands.push({ type: 'seek', deck, position_ms: targetMs });
	}
	const want = anchor?.playing ?? false;
	const playingNow = now.wasLoaded && now.playing;
	if (want && !playingNow) commands.push({ type: 'play', deck, playing: true });
	else if (!want && playingNow) commands.push({ type: 'play', deck, playing: false });
	return commands;
}

/** Decks with a track to rebuild, in deck order. */
export function decksToRebuild(folds: Record<DeckId, BoothDeckFold>): DeckId[] {
	return DECK_IDS.filter((deck) => folds[deck].track !== null);
}
