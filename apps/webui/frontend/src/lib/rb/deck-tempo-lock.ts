import type { DeckId } from '$lib/rb/deck-slots';
import type { DeckState } from '$lib/rb/deck-state-types';
import { beatSyncClockMaster, effectiveBeatSync } from '$lib/player/grid-features';
import { followerTempoLock } from '$lib/rb/tempo-edit';

type LockDeck = Pick<DeckState, 'playing' | 'is_master' | 'anlz' | 'beat_sync_enabled'>;

/** DECKUX-13420: why the engine refuses a tempo write on `deck` now, or null.
 * A playing Beat Sync follower of a playing master is locked; the master is
 * the one the engine syncs to (a gridless master is no clock). */
export function deckTempoLock(
	deck: DeckId,
	states: Readonly<Record<DeckId, LockDeck>>,
	deckIds: readonly DeckId[]
): string | null {
	const master = deckIds.find((candidate) => states[candidate].is_master);
	const syncMaster =
		master !== undefined && states[master].playing
			? beatSyncClockMaster(master, states[master])
			: null;
	return followerTempoLock({
		deck,
		playing: states[deck].playing,
		beatSync: effectiveBeatSync(states[deck]),
		syncMaster
	});
}

/** A pitch fader move on a locked follower is ignored, the rekordbox way:
 * no tempo command, no error toast. The engine guard stays for other callers. */
export function pitchFaderSendsTempo(
	deck: DeckId,
	states: Readonly<Record<DeckId, LockDeck>>,
	deckIds: readonly DeckId[]
): boolean {
	return deckTempoLock(deck, states, deckIds) === null;
}
