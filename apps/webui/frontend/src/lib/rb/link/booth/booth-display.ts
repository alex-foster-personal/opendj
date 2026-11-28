/**
 * Shared booth, control laptop: playhead extrapolation from the audio laptop's position samples
 * (BOOTH-CONTRACT.md "Position samples", slice S2 `booth-mirror`). Pure.
 *
 * The audio laptop sends, at 20 Hz per playing deck, `{kind: "pos", deck, pos_frames, at_link_us,
 * rate}`: the AUDIBLE position at that Link host time and the rate it is playing at. The control
 * laptop draws its playheads, time and phase from the newest sample, extrapolated per frame with
 * `rate`. Samples ride the unordered `booth-ctl` channel, so an older sample arriving after a newer
 * one is dropped (and counted), never shown.
 *
 * Hot path: one ingest per sample and one read per drawn frame per deck. Both write and read
 * preallocated typed arrays only; nothing is allocated per sample or per frame (B2BBOOTH-30).
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 B2BBOOTH-24 the control laptop shows the audio laptop's playheads from position samples.
 *     [if] a sample says frame F at Link time T at rate R [then] the shown position at t is F + (t - T) x 48 kHz x R
 *     [if] an older sample arrives after a newer one [then] it is dropped and counted
 *     [if] no sample arrived for 2 s [then] the deck reads stale (1.9 s does not)
 *   ✔︎ ✅ 🎯 B2BBOOTH-30 no allocation per position sample on the display path.
 *     [if] a million samples are ingested and read [then] the heap does not grow with them
 */

import { DECK_IDS } from '$lib/player/constants';
import type { DeckId } from '$lib/rb/deck-slots';

/** Frames on the wire count a 48 kHz timeline, whatever the file's own rate (contract guess:
 * the contract says `pos_frames` without naming a rate; this one constant changes it). */
export const BOOTH_FRAME_RATE = 48_000;
/** A deck with no sample for this long reads stale (contract: "marked stale after 2 s"). */
export const BOOTH_DISPLAY_STALE_US = 2_000_000;

/** The core protocol's `pos` message body; `kind`, when present, must be "pos". */
export interface BoothPositionSample {
	kind?: 'pos';
	deck: DeckId;
	pos_frames: number;
	at_link_us: number;
	/** Effective playback rate (base x every temporary offset); 0 for a paused deck. */
	rate: number;
}

export function boothFramesToMs(frames: number): number {
	return (frames * 1000) / BOOTH_FRAME_RATE;
}

export function boothMsToFrames(ms: number): number {
	return Math.round((ms * BOOTH_FRAME_RATE) / 1000);
}

export interface BoothDisplay {
	/** Keep `sample` if it is newer than the one held for its deck; false when dropped. */
	ingest(sample: Readonly<BoothPositionSample>, receivedLinkUs: number): boolean;
	/** Extrapolated position at Link time `atLinkUs`, or null before the deck's first sample. */
	positionFrames(deck: DeckId, atLinkUs: number): number | null;
	positionMs(deck: DeckId, atLinkUs: number): number | null;
	/** The rate of the newest sample, or null before the first. */
	rate(deck: DeckId): number | null;
	/** True when no sample arrived in the last 2 s (or none ever). */
	isStale(deck: DeckId, nowLinkUs: number): boolean;
	droppedOutOfOrder(): number;
	reset(deck?: DeckId): void;
}

const SLOTS = DECK_IDS.length + 1; // index by deck id, slot 0 unused

function _assertDeck(deck: number): asserts deck is DeckId {
	if (!(DECK_IDS as readonly number[]).includes(deck))
		throw new RangeError(`booth display: deck must be 1..4, got ${deck}`);
}

function _assertSample(sample: Readonly<BoothPositionSample>): void {
	if (sample.kind !== undefined && sample.kind !== 'pos')
		throw new TypeError(`booth display: kind must be "pos", got ${String(sample.kind)}`);
	_assertDeck(sample.deck);
	if (!Number.isFinite(sample.pos_frames))
		throw new RangeError(`booth display: pos_frames must be finite, got ${sample.pos_frames}`);
	if (!Number.isFinite(sample.at_link_us))
		throw new RangeError(`booth display: at_link_us must be finite, got ${sample.at_link_us}`);
	if (!Number.isFinite(sample.rate) || sample.rate < 0)
		throw new RangeError(`booth display: rate must be finite and >= 0, got ${sample.rate}`);
}

export function createBoothDisplay(): BoothDisplay {
	const frames = new Float64Array(SLOTS);
	const atUs = new Float64Array(SLOTS);
	const rates = new Float64Array(SLOTS);
	const receivedUs = new Float64Array(SLOTS);
	const has = new Uint8Array(SLOTS);
	let dropped = 0;

	const positionFrames = (deck: DeckId, atLinkUs: number): number | null => {
		if (has[deck] === 0) return null;
		return frames[deck] + ((atLinkUs - atUs[deck]) / 1e6) * BOOTH_FRAME_RATE * rates[deck];
	};

	return {
		ingest(sample, receivedLinkUs) {
			_assertSample(sample);
			const deck = sample.deck;
			if (has[deck] === 1 && sample.at_link_us <= atUs[deck]) {
				dropped += 1;
				return false;
			}
			frames[deck] = sample.pos_frames;
			atUs[deck] = sample.at_link_us;
			rates[deck] = sample.rate;
			receivedUs[deck] = receivedLinkUs;
			has[deck] = 1;
			return true;
		},
		positionFrames,
		positionMs(deck, atLinkUs) {
			const f = positionFrames(deck, atLinkUs);
			return f === null ? null : boothFramesToMs(f);
		},
		rate(deck) {
			return has[deck] === 0 ? null : rates[deck];
		},
		isStale(deck, nowLinkUs) {
			return has[deck] === 0 || nowLinkUs - receivedUs[deck] >= BOOTH_DISPLAY_STALE_US;
		},
		droppedOutOfOrder() {
			return dropped;
		},
		reset(deck) {
			if (deck === undefined) {
				has.fill(0);
				return;
			}
			_assertDeck(deck);
			has[deck] = 0;
		}
	};
}
