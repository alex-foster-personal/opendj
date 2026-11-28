/**
 * LINK-40 session tempo controls, pure half (mock v5 V4-4, approved by the maintainer
 * Sat 10 Oct 2026): nudge -1 / -0.1 / +0.1 / +1 BPM, and "Ramp to X over N
 * bars". Rules:
 * - only the leading laptop (YOUR TURN, role on_air) moves the session tempo;
 *   everyone else gets the reason ("Switch to your turn to change tempo");
 * - a nudge glides over one beat, from where the tempo is (or is heading);
 * - a ramp starts on the next bar line and is linear in beats;
 * - losing ON AIR (the other laptop took over) or the connection stops a
 *   running move and holds the tempo reached so far.
 * No Svelte, no DOM, no fetch: the live half is link-session-tempo.svelte.ts.
 */

/** Ableton Link's own tempo range. */
export const LINK_BPM_MIN = 20;
export const LINK_BPM_MAX = 999;
/** The panel's nudge buttons, in BPM. */
export const LINK_NUDGE_STEPS = [-1, -0.1, 0.1, 1] as const;
/** The panel's ramp lengths, in bars. */
export const LINK_RAMP_BAR_CHOICES = [4, 8, 16, 32] as const;
/** Largest single nudge the API takes, in BPM. */
export const LINK_NUDGE_MAX_BPM = 8;
/** Longest ramp the API takes, in bars. */
export const LINK_RAMP_MAX_BARS = 64;
/** A step closer than this to the last applied tempo is not resent (Link rounds ~1e-6). */
export const LINK_TEMPO_APPLY_EPSILON_BPM = 0.005;

export interface SessionTempoGate {
	enabled: boolean;
	connected: boolean;
	role: 'on_air' | 'following';
	bpm: number | null;
}

/** Why the session tempo controls are inert right now, or null when they work. */
export function sessionTempoBlockReason(view: SessionTempoGate): string | null {
	if (!view.enabled) return 'Join B2B Link to change the session tempo.';
	if (!view.connected) return 'Link is not connected, so the session tempo is held.';
	if (view.bpm === null) return 'Session tempo not reported yet.';
	if (view.role !== 'on_air')
		return 'Switch to your turn to change tempo: only the laptop whose turn it is sets the session tempo.';
	return null;
}

export interface TempoMove {
	kind: 'nudge' | 'ramp';
	from: number;
	to: number;
	/** Session beat the move starts on. */
	startBeat: number;
	/** Length in session beats. */
	beats: number;
	/** Ramp length in bars; null for a nudge. */
	bars: number | null;
}

function _checkBpm(name: string, bpm: number): void {
	if (!Number.isFinite(bpm) || bpm < LINK_BPM_MIN || bpm > LINK_BPM_MAX) {
		throw new RangeError(`${name} must be ${LINK_BPM_MIN}..${LINK_BPM_MAX} BPM, got ${bpm}`);
	}
}

function _checkBeat(beat: number): void {
	if (!Number.isFinite(beat)) throw new RangeError(`session beat must be finite, got ${beat}`);
}

/**
 * A nudge of `delta` BPM gliding over one beat from now. It stacks on a move
 * already heading somewhere (two quick +0.1 presses end 0.2 up, never 0.1).
 */
export function planNudge(
	currentBpm: number,
	heading: number | null,
	delta: number,
	beatNow: number
): TempoMove {
	_checkBpm('session tempo', currentBpm);
	_checkBeat(beatNow);
	if (!Number.isFinite(delta) || delta === 0 || Math.abs(delta) > LINK_NUDGE_MAX_BPM) {
		throw new RangeError(
			`nudge must be a non-zero BPM step up to ${LINK_NUDGE_MAX_BPM}, got ${delta}`
		);
	}
	const to = Math.round(((heading ?? currentBpm) + delta) * 100) / 100;
	_checkBpm('nudged tempo', to);
	return { kind: 'nudge', from: currentBpm, to, startBeat: beatNow, beats: 1, bars: null };
}

/** The first bar line strictly after `beatNow` (a press right on a bar waits a whole bar). */
export function nextBarBeat(beatNow: number, quantum: number): number {
	_checkBeat(beatNow);
	if (!Number.isInteger(quantum) || quantum <= 0)
		throw new RangeError(`quantum must be a positive integer, got ${quantum}`);
	return (Math.floor(beatNow / quantum) + 1) * quantum;
}

/** A ramp from the current tempo to `to` over `bars` bars, starting on the next bar line. */
export function planRamp(
	currentBpm: number,
	to: number,
	bars: number,
	quantum: number,
	beatNow: number
): TempoMove {
	_checkBpm('session tempo', currentBpm);
	_checkBpm('ramp target', to);
	if (!Number.isInteger(bars) || bars < 1 || bars > LINK_RAMP_MAX_BARS) {
		throw new RangeError(`ramp length must be 1..${LINK_RAMP_MAX_BARS} whole bars, got ${bars}`);
	}
	return {
		kind: 'ramp',
		from: currentBpm,
		to,
		startBeat: nextBarBeat(beatNow, quantum),
		beats: bars * quantum,
		bars
	};
}

/** Where `move` puts the session tempo at session beat `beat`: linear in beats, held before the start. */
export function tempoAtBeat(
	move: TempoMove,
	beat: number
): { bpm: number; started: boolean; done: boolean } {
	_checkBeat(beat);
	if (beat < move.startBeat) return { bpm: move.from, started: false, done: false };
	const fraction = Math.min(1, (beat - move.startBeat) / move.beats);
	return { bpm: move.from + (move.to - move.from) * fraction, started: true, done: fraction >= 1 };
}

/** Progress for the panel: the bar the ramp is in (1-based) and the fraction done. */
export function rampProgress(
	move: TempoMove,
	beat: number
): { bar: number; bars: number; fraction: number } {
	const bars = move.bars ?? 1;
	const fraction = Math.max(0, Math.min(1, (beat - move.startBeat) / move.beats));
	return { bar: Math.min(bars, Math.floor(fraction * bars) + 1), bars, fraction };
}

/**
 * One tick of a running move: the tempo to apply now (null when nothing needs
 * sending) and whether the move is finished. The final target is always sent.
 */
export function stepTempoMove(
	move: TempoMove,
	beat: number,
	lastApplied: number | null
): { apply: number | null; done: boolean } {
	const at = tempoAtBeat(move, beat);
	if (!at.started) return { apply: null, done: false };
	const bpm = at.done ? move.to : Math.round(at.bpm * 1000) / 1000;
	const moved = lastApplied === null || Math.abs(bpm - lastApplied) >= LINK_TEMPO_APPLY_EPSILON_BPM;
	return { apply: moved || (at.done && bpm !== lastApplied) ? bpm : null, done: at.done };
}

/** Why a running move must stop now (ON AIR lost, connection lost), or null to keep going. */
export function tempoMoveStopReason(view: SessionTempoGate): string | null {
	if (!view.enabled || !view.connected)
		return 'Link connection lost: tempo held where the move had reached.';
	if (view.role !== 'on_air')
		return 'The other DJ took their turn: tempo held where the move had reached.';
	return null;
}

export type TempoApplyPlan =
	{ kind: 'deck'; deck: number; ratio: number } | { kind: 'propose'; bpm: number };

/**
 * How to reach `bpm` on the ON AIR laptop. While the session holds a playing
 * master deck, the deck itself moves (a `tempo` command, like a fader move) and
 * the session lock proposes it, so the deck the room hears and the session
 * never disagree. With no deck held, the tempo is proposed to Link directly.
 */
export function tempoApplyPlan(
	bpm: number,
	held: { deck: number; pitch: number; effectiveBpm: number | null } | null
): TempoApplyPlan {
	_checkBpm('session tempo', bpm);
	if (held === null || held.effectiveBpm === null || held.effectiveBpm <= 0)
		return { kind: 'propose', bpm };
	return { kind: 'deck', deck: held.deck, ratio: (held.pitch * bpm) / held.effectiveBpm };
}
