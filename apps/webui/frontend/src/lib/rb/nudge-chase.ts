/**
 * Sync-aware nudge chase (JOGWHEEL-02): how a LOCKED deck (Link-held, or a
 * BEAT SYNC follower) closes the gap to a phase target the DJ just moved.
 *
 * Ported from the feel demo the maintainer approved on Sat 10 Oct 2026 (sync-aware
 * mode, `nudge-feel-demo.html`): the drag moves the HELD phase target and a
 * proportional loop closes the gap over `CORRECT_S` with the bend clamped to
 * `MAX_BEND`, so a 10 ms nudge lands in about 0.3 s instead of the 3.3 s the
 * 0.3% steady-state trim cap takes. The loop is a plain P controller, not
 * Mixxx's sync engine; no Mixxx code is used (GPL), only the 8% clamp the
 * jog bend already shares (JOG_BEND.maxBend).
 *
 * The chase is only in force for `HOLD_AFTER_NUDGE_MS` after the DJ's last
 * nudge on that deck; outside it the lock's own quiet trim (0.3%, re-join
 * line) applies unchanged, so drift correction never turns into an audible
 * bend. While chasing, the lock must NOT re-join (a re-join seeks and forgets
 * the offset): the DJ asked for that error.
 *
 * A lock opts in by registering as a chase consumer (`registerChaseConsumer`);
 * only then does the drag router stop metering the offset at the trim cap and
 * hand it over at once. Without that, NUDGE-09's drain stays exactly as it was.
 *
 *   ✔︎ ✅ 🎯 JOGWHEEL-02 a 10 ms nudge on a locked deck is aligned within 5 ms in about 0.4 s.
 *     [if] the held target moves 10 ms [then] the simulated deck is within 5 ms of it in <= 0.4 s
 *     [if] the error is huge [then] the bend never passes MAX_BEND
 *     [if] no nudge happened in HOLD_AFTER_NUDGE_MS [then] the chase is not in force
 */
import type { DeckId } from '$lib/rb/deck-id';
import { JOG_BEND } from '$lib/rb/jog-bend';

export const NUDGE_CHASE = {
	/** Close the gap over this long (proportional gain 1 / CORRECT_S), the demo's SYNC_CORRECT_S. */
	CORRECT_S: 0.4,
	/** Largest chase bend, the jog bend's clamp (8%). */
	MAX_BEND: JOG_BEND.maxBend,
	/** Inside this the deck is on target: the lock's own deadband takes over. */
	DEADBAND_MS: 1,
	/** The chase stays in force this long after the last nudge, then the quiet trim resumes. */
	HOLD_AFTER_NUDGE_MS: 1500
} as const;

/** Rate offset (fraction) that closes `errorMs` (positive = deck AHEAD of its target). */
export function chaseBend(errorMs: number): number {
	if (!Number.isFinite(errorMs))
		throw new RangeError(`nudge chase: error must be finite, got ${errorMs}`);
	if (Math.abs(errorMs) < NUDGE_CHASE.DEADBAND_MS) return 0;
	const bend = -errorMs / (NUDGE_CHASE.CORRECT_S * 1000);
	return Math.max(-NUDGE_CHASE.MAX_BEND, Math.min(NUDGE_CHASE.MAX_BEND, bend));
}

export type ChaseLockKind = 'link' | 'beat_sync';

const _consumers = new Set<ChaseLockKind>();
const _lastNudgeMs: Record<DeckId, number> = {
	1: -Infinity,
	2: -Infinity,
	3: -Infinity,
	4: -Infinity
};

/** A lock that reads `chaseActive` and skips its re-join while chasing calls this once. */
export function registerChaseConsumer(kind: ChaseLockKind): void {
	_consumers.add(kind);
}

export function chaseConsumer(kind: ChaseLockKind): boolean {
	return _consumers.has(kind);
}

/** The DJ just nudged `deck` (drag router, on-screen wheel, agent). */
export function noteUserNudge(deck: DeckId, nowMs: number): void {
	_lastNudgeMs[deck] = nowMs;
}

/** Whether `deck`'s lock should chase (fast, clamped, no re-join) right now. */
export function chaseActive(deck: DeckId, nowMs: number): boolean {
	return nowMs - _lastNudgeMs[deck] <= NUDGE_CHASE.HOLD_AFTER_NUDGE_MS;
}
