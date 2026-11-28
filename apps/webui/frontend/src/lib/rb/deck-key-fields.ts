/**
 * DECK-KEY-01 / #14911: the key fields a loaded deck shows, copied from the
 * library row (TrackOut) by one rule on both engines. The Rust load path used
 * to copy `key` only, so a guess-only track read "--" instead of a dim "8A?"
 * and the KEY hover lost its source, and the previous track's guess and
 * source stayed on the deck.
 */
import type { DeckState } from './deck-state-types';

/** The TrackOut key fields; TrackOut spells every nullable field optional. */
export interface TrackKeyFields {
	key?: string | null;
	key_guess?: string | null;
	key_source?: string | null;
}

/** Copy a track's key, key guess and key source onto a deck, absent read as unknown (null). */
export function applyTrackKeyFields(
	st: Pick<DeckState, 'key' | 'key_guess' | 'key_source'>,
	track: TrackKeyFields
): void {
	st.key = track.key ?? null;
	st.key_guess = track.key_guess ?? null;
	st.key_source = track.key_source ?? null;
}
