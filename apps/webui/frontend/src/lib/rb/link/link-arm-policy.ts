/**
 * LINK-115: the bound on an armed quantized play (pure, no store, no clock of its own).
 *
 * Wed 14 Oct 2026, silver: a play press under Link refused in the background ("deck 1 has no
 * beat grid to match the session tempo"), the reason sat in `lastError` for 174 ms until the
 * next poll overwrote it, and the deck never started. An armed play now has a deadline: it
 * starts on the next bar, or it plays now with a visible, recorded reason. Never a silent wait.
 *
 * The bound, from the press, at the session tempo:
 * - waiting for a missing beat grid: at most ONE bar (`armGridWaitMs`), so a grid that lands
 *   in time still leaves a full bar to place the start;
 * - the whole arm: TWO bars plus `ARM_BOUND_SLACK_MS` (`armBoundMs`). The planned start is at
 *   most a bar plus the transport lead after it is planned, so a healthy start always lands
 *   inside the bound; one that has not started by then is not going to.
 * - a scheduled start is checked `ARM_CONFIRM_SLACK_MS` after its planned instant (output
 *   latency plus a poll), never later than the bound.
 */

/** Slack past two bars before an arm gives up (transport lead, output latency, a slow poll). */
export const ARM_BOUND_SLACK_MS = 1_000;
/** How long after its planned start a scheduled deck must be moving. */
export const ARM_CONFIRM_SLACK_MS = 500;
/** A deck counts as started once its playhead moved this far past the cursor it armed at. */
export const ARM_STARTED_MIN_ADVANCE_SEC = 0.02;
/** A Link clock read older than this cannot place a bar start (the page is not hearing the session). */
export const ARM_CLOCK_STALE_MS = 2_000;

function _barMs(bpm: number, quantum: number): number {
	if (!Number.isFinite(bpm) || bpm <= 0)
		throw new RangeError(`Link arm bound: session tempo must be > 0 BPM, got ${bpm}`);
	if (!Number.isFinite(quantum) || quantum <= 0)
		throw new RangeError(`Link arm bound: quantum must be > 0, got ${quantum}`);
	return (quantum * 60_000) / bpm;
}

/** The whole arm's bound from the press (ms): two bars plus slack. 5.53 s at 106 BPM. */
export function armBoundMs(bpm: number, quantum: number): number {
	return 2 * _barMs(bpm, quantum) + ARM_BOUND_SLACK_MS;
}

/** The longest an arm waits for a missing beat grid (ms): one bar. */
export function armGridWaitMs(bpm: number, quantum: number): number {
	return _barMs(bpm, quantum);
}

/** When a scheduled start is checked (page ms): its planned instant plus slack, capped at the deadline. */
export function armConfirmAtMs(plannedStartMs: number, deadlineMs: number): number {
	return Math.min(plannedStartMs + ARM_CONFIRM_SLACK_MS, deadlineMs);
}

/** Why the Link clock cannot place a bar start right now, or null when it can. */
export function armClockRefusal(
	clockOkAtMs: number | null,
	nowMs: number,
	staleMs: number
): string | null {
	if (clockOkAtMs === null) return 'the Link clock has not given a session timeline yet';
	const ageMs = nowMs - clockOkAtMs;
	return ageMs > staleMs
		? `the Link clock has not answered for ${(ageMs / 1000).toFixed(1)} s`
		: null;
}

/** Whether a scheduled deck is really playing: it reads playing AND its playhead moved off the
 * cursor it armed at (either way: a finished track restarts from 0). A start scheduled on a
 * stalled audio clock reads playing but never moves. */
export function armDeckStarted(input: {
	playing: boolean;
	armedCursorSec: number;
	positionNowSec: number;
}): boolean {
	return (
		input.playing &&
		Math.abs(input.positionNowSec - input.armedCursorSec) >= ARM_STARTED_MIN_ADVANCE_SEC
	);
}

export type LinkArmOutcome = 'on_bar' | 'played_now' | 'cancelled' | 'failed';

/** The words shown and recorded when an arm plays now instead of on the bar; `reason` names what
 * went wrong and how it played ("no beat grid yet, played unsynced"). */
export function armPlayedNowText(deck: number, reason: string): string {
	return `Deck ${deck} played off the Link bar: ${reason}.`;
}
