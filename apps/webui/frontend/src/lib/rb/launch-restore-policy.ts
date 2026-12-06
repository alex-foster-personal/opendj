/**
 * RESCUE-17257: what a relaunch brings back, decided in one place.
 *
 * Nothing is restored until a performance mode is chosen (the start menu's
 * mode gate, launch-state.svelte.ts). Then:
 *
 * | mode     | last exit | newest rescue snapshot | restore                                        |
 * |----------|-----------|------------------------|------------------------------------------------|
 * | Practice | any       | any                    | nothing (no rescue read, no saved session)     |
 * | Gig      | crash     | within 10 min          | rescue, decks PLAY on (RESCUE-02)              |
 * | Gig      | crash     | 10 min to 24 h         | rescue layout, decks loaded and PAUSED         |
 * | Gig      | clean     | within 24 h            | rescue layout, decks loaded and PAUSED         |
 * | Gig      | any       | none, or over 24 h     | saved session, decks loaded and PAUSED         |
 *
 * A clean exit is a quit the app confirmed (Cmd+Q confirm, the agent and ship
 * `lifecycle/quit`): the quit gate stamps `CLEAN_EXIT_STORAGE_KEY` before it
 * exits. A crash, force quit or power loss leaves no stamp, or one older than
 * the newest rescue snapshot, which is written every 2 s while a deck plays.
 * Only a crash mid-gig plays on by itself; a deck playing at a normal quit
 * comes back paused where it was.
 */
import { RESCUE_LAYOUT_WINDOW_MS, RESCUE_PLAY_WINDOW_MS } from './rescue-snapshot';

export const CLEAN_EXIT_STORAGE_KEY = 'opendj.performance.clean_exit_at_ms';

/** A rescue POST already in flight when the quit was confirmed may land just after the stamp. */
export const CLEAN_EXIT_SNAPSHOT_SLACK_MS = 5_000;

export type PerformanceRestoreContext = 'gig' | 'practice';
export type LastExit = 'clean' | 'crash';

export interface LaunchRestoreInput {
	context: PerformanceRestoreContext;
	last_exit: LastExit;
	/** Age of the newest rescue ring snapshot; null when the ring is empty. */
	rescue_age_ms: number | null;
}

export interface LaunchRestoreDecision {
	/** `skip`: do not read or replay the rescue ring. */
	rescue: 'skip' | 'layout' | 'play';
	/** Whether the browser-local saved session may load decks (only when rescue did not). */
	session: boolean;
	reason: string;
}

export function decideLaunchRestore(input: LaunchRestoreInput): LaunchRestoreDecision {
	if (input.context === 'practice') {
		return { rescue: 'skip', session: false, reason: 'Practice restores nothing (PERFMODE-17227)' };
	}
	const age = input.rescue_age_ms;
	if (age === null || age > RESCUE_LAYOUT_WINDOW_MS) {
		return {
			rescue: 'skip',
			session: true,
			reason: 'no rescue snapshot within 24 h; saved session, paused'
		};
	}
	if (input.last_exit === 'crash' && age <= RESCUE_PLAY_WINDOW_MS) {
		return {
			rescue: 'play',
			session: false,
			reason: 'crash mid-gig within 10 min: rescue plays on (RESCUE-02)'
		};
	}
	if (input.last_exit === 'crash') {
		return {
			rescue: 'layout',
			session: false,
			reason: 'crash over 10 min ago: rescue layout, paused (RESCUE-04)'
		};
	}
	return { rescue: 'layout', session: false, reason: 'clean quit: rescue layout, paused' };
}

/** Clean when the quit stamp is no older than the newest rescue snapshot (less a little slack). */
export function lastExitFrom(
	clean_exit_at_ms: number | null,
	newest_rescue_captured_at_ms: number | null
): LastExit {
	if (clean_exit_at_ms === null) return 'crash';
	if (newest_rescue_captured_at_ms === null) return 'clean';
	return clean_exit_at_ms + CLEAN_EXIT_SNAPSHOT_SLACK_MS >= newest_rescue_captured_at_ms
		? 'clean'
		: 'crash';
}

/** The stamp the quit gate wrote, or null; a value that is not a whole number is no stamp. */
export function readCleanExitStamp(storage: Pick<Storage, 'getItem'>): number | null {
	const raw = storage.getItem(CLEAN_EXIT_STORAGE_KEY);
	if (raw === null) return null;
	const value = Number(raw);
	if (!Number.isSafeInteger(value) || value <= 0) {
		console.warn(`[launch-restore] ignoring a malformed clean-exit stamp ${JSON.stringify(raw)}`);
		return null;
	}
	return value;
}

/** Called by the quit gate as a confirmed quit starts, before the shell exits. */
export function stampCleanExit(storage: Pick<Storage, 'setItem'>, now_ms: number): void {
	storage.setItem(CLEAN_EXIT_STORAGE_KEY, String(now_ms));
}

/** A session that has decided its restore drops the stamp, so a later crash reads as one. */
export function clearCleanExitStamp(storage: Pick<Storage, 'removeItem'>): void {
	storage.removeItem(CLEAN_EXIT_STORAGE_KEY);
}
