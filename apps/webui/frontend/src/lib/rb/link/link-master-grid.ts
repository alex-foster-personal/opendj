/**
 * The LINK lane's grid, pure half (LINK-108 as amended Mon 12 Oct 2026, LINK-113): the lane,
 * its bar numbers and the red phrase lines through every waveform row follow the MASTER deck's
 * beatgrid, the rekordbox / Traktor Link pattern ("the LINK tempo and grid always match
 * MASTER"). Link itself shares only the beat PHASE within its 4-beat quantum, so its raw count
 * says nothing about where the music's downbeat or phrase is.
 *
 * The anchor is a session beat in THIS laptop's raw Link count, in [0, phrase): the beat where
 * a MASTER phrase starts. Bars are every quantum beats from it, phrases every 4 bars.
 *
 *   ✔︎ ✅ 🎯 LINK-108 the anchor is the MASTER deck's phrase start, to the whole session beat.
 *     [if] the MASTER phrase starts 1 beat past a Link bar [then] the anchor keeps that beat
 *     [if] the track has phrase analysis [then] its latest phrase start is the phrase start
 *     [if] no MASTER deck plays on a grid [then] the anchor is the Link count's 0 (source 'link')
 *   ✔︎ ✅ 🎯 LINK-113 both laptops pick ONE MASTER and map it onto their own count.
 *     Rule: the ENGINE names the leader (LINKLANE-01, `lane_lead` on the clock answer: the ON AIR
 *     laptop, else the lower engine id; this laptop with no live partner). The leader's MASTER grid wins; with no MASTER there, the other laptop's; with neither, the
 *     leader's Link count. Each laptop publishes its OWN claim (never the resolved one, so two
 *     laptops cannot echo each other), and the reader maps it through the bar phase it carries.
 *     [if] raw counts differ by 1, 2, 3 or 5 bars [then] both resolve the same music beat
 *     [if] the reader samples up to 2 beats off [then] the mapped anchor is unchanged
 *     [if] the engine names the peer as leader [then] the peer's MASTER wins on this laptop
 *     [if] the engine has named no leader (an older engine) [then] this laptop's grid leads
 *
 * No Svelte, no DOM, no allocation in the per-frame helpers.
 */
import type { AnlzBeat, AnlzPhrase } from '$lib/rb/anlz-types';
import { gridBeatPosition } from '$lib/rb/beat-sync-math';
import { LINK_PHRASE_BARS } from '$lib/rb/link/link-phrase-lines';

/** Where the lane's grid comes from: a MASTER deck's beatgrid, or the Link count (fallback). */
export type LaneGridSource = 'master' | 'link';

/** One laptop's own grid: its anchor (in its own raw count) and where it came from. */
export interface LaneGridOwn {
	anchorBeat: number;
	source: LaneGridSource;
}

/** LINKLANE-01: whose grid leads, as the engine names it from this laptop's side. */
export type LaneLead = 'self' | 'peer';

/** The lane's grid on this laptop, and whose MASTER (or Link count) it is. */
export interface LaneGrid extends LaneGridOwn {
	from: 'self' | 'peer';
}

/** What a laptop publishes (ui-mirror `link_session.phrase`, read as now-playing `link_phrase`). */
export interface LaneGridClaim {
	/** Beats into the phrase at the sampled beat, in [0, phrase). */
	beat_in_phrase: number;
	/** The anchor's beat within the Link bar, in [0, quantum): the part a peer cannot infer to
	 * better than its sampling error, so it is sent and the mapping only rounds whole bars. */
	bar_phase_beats: number;
	source: LaneGridSource;
}

function _mod(x: number, period: number): number {
	return x - period * Math.floor(x / period);
}

/** Grid index of the latest analysed (non-ambient) phrase start at or before `positionSec`,
 * rounded to its beat, or null when the analysis has none there or it is off the grid. */
function _phraseStartIndex(
	beats: readonly AnlzBeat[],
	phrases: readonly AnlzPhrase[],
	positionSec: number
): number | null {
	let startS: number | null = null;
	for (const phrase of phrases) {
		if (phrase.ambient === true || phrase.start_s > positionSec) continue;
		if (startS === null || phrase.start_s > startS) startS = phrase.start_s;
	}
	if (startS === null) return null;
	const index = gridBeatPosition(beats, startS);
	return index === null ? null : Math.round(index);
}

/** Deck beats from the deck's phrase start at `positionSec`, in [0, phraseBeats): the latest
 * analysed phrase start (`phrases`, pass [] for none), else counted from the grid's first
 * downbeat. Null off the grid, or with no phrase start and no downbeat. */
export function deckPhrasePosition(
	beats: readonly AnlzBeat[],
	positionSec: number,
	phraseBeats: number,
	phrases: readonly AnlzPhrase[]
): number | null {
	const index = gridBeatPosition(beats, positionSec);
	if (index === null) return null;
	const analysed = _phraseStartIndex(beats, phrases, positionSec);
	const start = analysed ?? beats.findIndex((beat) => beat.n === 1);
	if (start < 0) return null;
	return _mod(index - start, phraseBeats);
}

/** The MASTER deck's phrase start on the session, in [0, phrase): `deckPhraseBeats` deck beats
 * before `sessionBeat`, rounded to the WHOLE session beat. The Link hold keeps the deck's beats
 * on session beats and reports, never walks, a whole-beat bar offset, so the phrase start is a
 * session beat; rounding to the bar (the old rule) hid exactly that offset. */
export function masterPhraseAnchorBeat(input: {
	sessionBeat: number;
	deckPhraseBeats: number;
	sessionBeatsPerDeckBeat: number;
	quantum: number;
}): number {
	const start = input.sessionBeat - input.deckPhraseBeats * input.sessionBeatsPerDeckBeat;
	return _mod(Math.round(start), input.quantum * LINK_PHRASE_BARS);
}

/** What this laptop publishes at `beat` of its own count for its own grid `own`. */
export function laneGridClaim(beat: number, own: LaneGridOwn, quantum: number): LaneGridClaim {
	return {
		beat_in_phrase: _mod(beat - own.anchorBeat, quantum * LINK_PHRASE_BARS),
		bar_phase_beats: _mod(own.anchorBeat, quantum),
		source: own.source
	};
}

/**
 * A peer's anchor in THIS laptop's count, from its claim and this laptop's beat at the moment
 * the peer sampled it. Link holds the two counts in phase within the bar, so they differ by
 * whole bars; with the bar phase carried in the claim only that whole-bar count is inferred,
 * which absorbs a sampling error up to 2 beats (about 0.9 s at 128 BPM).
 */
export function laneAnchorFromPeer(
	localBeatAtSample: number,
	peerBeatInPhrase: number,
	peerBarPhaseBeats: number,
	quantum: number
): number {
	const wholeBars =
		quantum * Math.round((localBeatAtSample - peerBeatInPhrase - peerBarPhaseBeats) / quantum);
	return _mod(peerBarPhaseBeats + wholeBars, quantum * LINK_PHRASE_BARS);
}

/** LINK-113: the one grid both laptops draw. `peer` is the partner's grid mapped onto this
 * laptop's count (`laneAnchorFromPeer`); `lead` is the engine's verdict (LINKLANE-01), and with
 * none (an older engine) this laptop's grid leads, which `from` says. */
export function resolveLaneGrid(
	self: LaneGridOwn,
	peer: LaneGridOwn | null,
	lead: LaneLead | null
): LaneGrid {
	const mine: LaneGrid = { anchorBeat: self.anchorBeat, source: self.source, from: 'self' };
	if (peer === null) return mine;
	const theirs: LaneGrid = { anchorBeat: peer.anchorBeat, source: peer.source, from: 'peer' };
	const [leader, other] = lead === 'peer' ? [theirs, mine] : [mine, theirs];
	if (leader.source === 'master') return leader;
	if (other.source === 'master') return other;
	return leader;
}

/** The lane's hover words for its grid source (the `data-lane-grid-source` attribute says the same to agents). */
export function laneGridSourceTitle(grid: LaneGrid): string {
	if (grid.source === 'master') {
		const whose = grid.from === 'self' ? "this laptop's" : "the other laptop's";
		return `Bars and numbers follow ${whose} MASTER deck beatgrid: 1 is its phrase start, red lines its downbeats.`;
	}
	return 'No MASTER deck is playing on a beatgrid on either laptop, so bars follow the Link session count.';
}
