/**
 * Played-this-session marks for sampler slots (item 3, Mon 16 Nov 2026).
 *
 * Requirements (mini-PRD):
 *   ✔︎ a slot played on the master this session is marked, and the mark ages by deck tracks
 *     [if] a slot played and 0 to 2 deck tracks went by since [then] its tone is 'fresh' [else ⛔️]
 *     [if] 3 to 5 deck tracks went by since its last play [then] its tone is 'fading' [else ⛔️]
 *     [if] 6 or more went by [then] it is 'stale' until it is played again [else ⛔️]
 *   ✔︎ a deck track counts once per load, when that load first plays
 *     [if] one load plays, pauses and plays again [then] the tally rises by 1 [else ⛔️]
 *     [if] the same track is loaded again and plays [then] it counts again [else ⛔️]
 *   ✔︎ session only: nothing here is saved; a never-played slot has tone 'none'
 * Pure: no DOM, no store; the store feeds it deck states and slot phases.
 */

/** The owner adjusts these (CORE defaults, Mon 16 Nov): tracks gone by since the slot's last play. */
export const PLAYED_TONES = {
	/** full green while at most this many deck tracks went by */
	freshUpTo: 2,
	/** paler green up to this many; red from the next one on */
	fadingUpTo: 5
} as const;

export type PlayedTone = 'none' | 'fresh' | 'fading' | 'stale';

/** Tone of a slot last played when the deck tally was `playedAt` (undefined = not this session). */
export function playedTone(
	playedAt: number | undefined,
	tally: number,
	tones: { freshUpTo: number; fadingUpTo: number } = PLAYED_TONES
): PlayedTone {
	if (playedAt === undefined) return 'none';
	const gone = tally - playedAt;
	if (gone <= tones.freshUpTo) return 'fresh';
	if (gone <= tones.fadingUpTo) return 'fading';
	return 'stale';
}

/** Plain words for a tone, for tooltips and agents. */
export function playedToneText(tone: PlayedTone, tracksSince: number | null): string {
	switch (tone) {
		case 'none':
			return 'Not played this session';
		case 'fresh':
		case 'fading':
			return `Played this session, ${tracksSince} deck ${tracksSince === 1 ? 'track' : 'tracks'} ago`;
		case 'stale':
			return `Played this session, ${tracksSince} deck tracks ago: not used for a while`;
		default: {
			const _exhaustive: never = tone;
			throw new Error(`Unhandled played tone: ${String(_exhaustive)}`);
		}
	}
}

export interface DeckLoadSample {
	/** null when the deck is empty */
	stableId: string | null;
	loadGeneration: number;
	playing: boolean;
}

/** Counts deck tracks gone by: each deck load counts once, the first time it plays. */
export function createDeckTrackTally(): {
	observe: (deck: number, s: DeckLoadSample) => void;
	readonly count: number;
} {
	const counted = new Map<number, string>();
	let count = 0;
	return {
		observe(deck, s) {
			if (s.stableId === null || !s.playing) return;
			const key = `${s.stableId}#${s.loadGeneration}`;
			if (counted.get(deck) === key) return;
			counted.set(deck, key);
			count += 1;
		},
		get count() {
			return count;
		}
	};
}
