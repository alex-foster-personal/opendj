/**
 * LINK-40 session tempo controls, live half. The B2B panel's nudge and ramp
 * buttons and the agent hook (`window.musicDjToolsLinkTempo`) call the same
 * three functions here, so a press and an agent reach the same code.
 *
 * Built ON TOP of link-session.svelte.ts without editing it: the gate reads the
 * public `linkSession` store, the beat comes from `linkBeatNow`, and each step
 * is applied through `tempoApplyPlan` (a `tempo` command on the held master
 * deck, which the session lock then proposes, or a direct Link proposal when no
 * deck is held). Pure rules: link-session-tempo-math.ts.
 */
import { proposeLinkTempo } from '$lib/api';
import { DECK_IDS, type DeckId } from '$lib/player/constants';
import { deckEffectiveBpm, deckStates } from '$lib/player/state.svelte';
import { linkBeatNow } from './link-beat-now';
import { linkSession } from './link-session-state.svelte';
import { linkHoldsDeck } from './link-session-lazy';
import {
	planNudge,
	planRamp,
	rampProgress,
	sessionTempoBlockReason,
	stepTempoMove,
	tempoApplyPlan,
	tempoMoveStopReason,
	type TempoMove
} from './link-session-tempo-math';

/** Tick period while a move runs: 20 steps a second keeps a one-beat glide smooth. */
const TICK_MS = 50;

export interface LinkSessionTempoView {
	move: TempoMove | null;
	/** Why the last move stopped early, or why a step failed. */
	notice: string | null;
	error: string | null;
}

export const linkSessionTempo = $state<LinkSessionTempoView>({
	move: null,
	notice: null,
	error: null
});

type TempoDispatch = (command: { type: 'tempo'; deck: DeckId; ratio: number }) => Promise<unknown>;
let _dispatchTempo: TempoDispatch | null = null;
let _timer: ReturnType<typeof setInterval> | null = null;
let _lastApplied: number | null = null;
let _applying = false;

/** The page wires in its typed dispatcher's `tempo` entry point (the same queue as a fader move). */
export function installLinkSessionTempo(dispatch: TempoDispatch | null): void {
	_dispatchTempo = dispatch;
	if (dispatch === null) _stop(null);
}

/** Why the controls are inert right now, or null. */
export function linkSessionTempoBlockReason(): string | null {
	return sessionTempoBlockReason(linkSession);
}

function _beatNow(): number {
	const beat = linkBeatNow(performance.now());
	if (beat === null) throw new Error('Session beat unknown: Link is not connected');
	return beat;
}

function _requireGate(): number {
	const reason = linkSessionTempoBlockReason();
	if (reason !== null) throw new Error(reason);
	return linkSession.bpm as number;
}

function _heldDeck(): { deck: number; pitch: number; effectiveBpm: number | null } | null {
	const deck = linkSession.lockedDeck;
	if (deck === null || !DECK_IDS.includes(deck as DeckId) || !linkHoldsDeck(deck)) return null;
	return {
		deck,
		pitch: deckStates[deck as DeckId].pitch,
		effectiveBpm: deckEffectiveBpm(deck as DeckId)
	};
}

async function _apply(bpm: number): Promise<void> {
	const plan = tempoApplyPlan(bpm, _heldDeck());
	if (plan.kind === 'deck') {
		if (_dispatchTempo === null) throw new Error('Session tempo has no tempo dispatcher installed');
		await _dispatchTempo({ type: 'tempo', deck: plan.deck as DeckId, ratio: plan.ratio });
	} else {
		await proposeLinkTempo(plan.bpm);
	}
	_lastApplied = bpm;
}

function _stop(notice: string | null): void {
	if (_timer !== null) clearInterval(_timer);
	_timer = null;
	_lastApplied = null;
	linkSessionTempo.move = null;
	linkSessionTempo.notice = notice;
}

async function _tick(): Promise<void> {
	const move = linkSessionTempo.move;
	if (move === null || _applying) return;
	const stop = tempoMoveStopReason(linkSession);
	if (stop !== null) {
		_stop(stop);
		return;
	}
	const beat = linkBeatNow(performance.now());
	if (beat === null) return;
	const step = stepTempoMove(move, beat, _lastApplied);
	_applying = true;
	try {
		if (step.apply !== null) await _apply(step.apply);
		if (step.done) _stop(null);
	} catch (error) {
		linkSessionTempo.error = error instanceof Error ? error.message : String(error);
		_stop('Tempo move stopped: a step failed.');
	} finally {
		_applying = false;
	}
}

function _run(move: TempoMove): TempoMove {
	if (_timer !== null) clearInterval(_timer);
	_lastApplied = null;
	linkSessionTempo.move = move;
	linkSessionTempo.notice = null;
	linkSessionTempo.error = null;
	_timer = setInterval(() => void _tick(), TICK_MS);
	void _tick();
	return move;
}

/** Nudge the session tempo by `delta` BPM, gliding over one beat. Throws with the reason when refused. */
export function nudgeSessionTempo(delta: number): TempoMove {
	const bpm = _requireGate();
	const running = linkSessionTempo.move;
	// A nudge during a ramp replaces it (the DJ took the tempo by hand); during a glide it stacks.
	const heading = running !== null && running.kind === 'nudge' ? running.to : null;
	return _run(planNudge(bpm, heading, delta, _beatNow()));
}

/** Ramp the session tempo to `to` BPM over `bars` bars from the next bar line. Throws with the reason when refused. */
export function rampSessionTempo(to: number, bars: number): TempoMove {
	const bpm = _requireGate();
	const quantum = linkSession.quantum > 0 ? linkSession.quantum : 4;
	return _run(planRamp(bpm, to, bars, quantum, _beatNow()));
}

/** Stop a running ramp or glide; the tempo stays where it got to. */
export function stopSessionTempo(): void {
	_stop(linkSessionTempo.move === null ? null : 'Tempo move stopped; tempo held.');
}

/** Plain data for the panel and the agent hook. */
export function linkSessionTempoStatus(): Record<string, unknown> {
	const move = linkSessionTempo.move;
	const beat = linkSession.connected ? linkBeatNow(performance.now()) : null;
	return {
		blocked_reason: linkSessionTempoBlockReason(),
		session_bpm: linkSession.bpm,
		role: linkSession.role,
		move:
			move === null
				? null
				: {
						...move,
						progress: beat === null ? null : rampProgress(move, beat),
						started: beat !== null && beat >= move.startBeat
					},
		notice: linkSessionTempo.notice,
		error: linkSessionTempo.error
	};
}

/**
 * Agent parity (house rule): every panel tempo control without the UI.
 * `window.musicDjToolsLinkTempo.nudge(0.1)`, `.ramp(128, 8)`, `.stop()`,
 * `.status()`, and `.takeOver()` (the `link_role` command, same as the button).
 */
export function installLinkSessionTempoWindowHook(takeOver: () => Promise<unknown>): () => void {
	const hook = {
		version: 1,
		status: linkSessionTempoStatus,
		nudge: (delta: number) => nudgeSessionTempo(delta),
		ramp: (to: number, bars: number) => rampSessionTempo(to, bars),
		stop: () => stopSessionTempo(),
		takeOver
	};
	(window as unknown as { musicDjToolsLinkTempo?: typeof hook }).musicDjToolsLinkTempo = hook;
	return () => {
		delete (window as unknown as { musicDjToolsLinkTempo?: typeof hook }).musicDjToolsLinkTempo;
	};
}
