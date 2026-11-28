/**
 * What happens to the Gig engine when Gig (/performance) is left.
 *
 * Gig owns the audio engine singleton and its unmount teardown mutes, pauses
 * and disposes it (PERFMODE-14). Where the app is going decides how much of
 * that runs:
 *
 * - PERFMODE-16116, a backstage page (Settings, Pairings, Admin...): nothing.
 *   The teardown is PARKED and the room keeps playing. It is settled at the
 *   next destination that is not backstage, exactly as if Gig had been left
 *   for that destination directly.
 * - Library: the master deck's track CARRIES OVER to the library's own
 *   preview player at the same position (no EQ, FX or stems), all decks pause,
 *   and the whole engine is HELD for a grace period. A return inside the grace
 *   finds every deck as it was. When the grace runs out only memory is
 *   released (the teardown disposes the engine); the configuration (the
 *   session snapshot: deck loads, cues, mixer) is kept so a later return
 *   restores from it.
 * - Player: the master deck's track is handed to the same light player as
 *   Library's (PERFMODE-16543), then the teardown runs; Player builds no
 *   deck graph of its own and receives the carried track. The configuration
 *   is kept, so a return to Gig restores every deck from the session snapshot
 *   (#16213).
 * - Practice, another Gig mount: handed over; they take the engine.
 * - Practice left for Library or Player (PRACTICE-16545): Practice's playing
 *   track goes to the same light player, then Practice's teardown runs. There
 *   is no hold: a return to Practice or Gig starts from its own state.
 * - A document unload (window close, reload): the teardown runs at once.
 * - GIGLEAVE-16473, "keep the set playing" (the leave modal's third choice):
 *   PARKED like a backstage exit wherever the app goes, until Gig is
 *   returned to or a route that takes the engine (Player, Practice) mounts.
 *
 * The carried track is played and read back through a handle the library
 * side registers, so this module (loaded by the root layout) imports neither
 * the engine nor the library preview.
 */
import {
	isLibraryWorkspaceRoutePath,
	isPerformanceRoutePath,
	isSecondScreenRoutePath,
	isTrackifyRoutePath
} from '$lib/rb/performance-preset';

type DeckId = 1 | 2 | 3 | 4;

/** How long Library holds the left Gig engine before releasing its memory. */
export const LIBRARY_HOLD_GRACE_MS = 30_000;
/** The Gig URL parameter that sets the grace for one visit (tests, perf runs). */
export const LIBRARY_GRACE_PARAM = 'library_grace_ms';

export type GigExit = 'parked' | 'held' | 'handed-over' | 'torn-down';

/** The master deck's track at the moment Gig was left. */
export interface GigCarry {
	deck: DeckId;
	stable_id: string;
	position_ms: number;
	duration_ms: number;
	playing: boolean;
	/** The deck's track title, for the Library bar to name it; null when unknown. */
	title?: string | null;
}

/** What Gig hands over when it unmounts. */
export interface GigExitPlan {
	/** The full PERFMODE-14 teardown: mute, pause, dispose. */
	teardown(): void;
	/** The master deck (else the one playing deck), or null when nothing is loaded. */
	readCarry(): GigCarry | null;
	/** Pause every deck without muting or disposing anything. */
	pauseDecks(): void;
	/** The grace for this exit, from `libraryGraceMsFromSearch`. */
	graceMs: number;
	/** PERFMODE-16526: hand `carry` to the light player, then pause the decks;
	 * settles once the decks are paused (never rejects). */
	handOver?(carry: GigCarry): Promise<void>;
}

/** The library's playback of a carried track, registered by the library side. */
export interface CarryPlayback {
	stable_id: string;
	read(): { position_ms: number; playing: boolean };
	stop(): void;
}

export type GigHoldState = 'none' | 'parked' | 'held' | 'released';

/** What a mounting Gig finds. */
export type GigReclaim =
	| { kind: 'none' }
	/** The engine was kept: decks are loaded as left. */
	| { kind: 'live'; carry: GigCarry | null }
	/** The grace ran out: the engine was released, restore from the kept snapshot. */
	| { kind: 'restore'; carry: GigCarry | null };

export interface GigParkTimers {
	setTimeout(fn: () => void, ms: number): unknown;
	clearTimeout(handle: unknown): void;
	now(): number;
}

const _defaultTimers: GigParkTimers = {
	setTimeout: (fn, ms) => setTimeout(fn, ms),
	clearTimeout: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
	now: () => Date.now()
};

let _state: GigHoldState = 'none';
let _plan: GigExitPlan | null = null;
let _timer: unknown = null;
let _timers: GigParkTimers = _defaultTimers;
let _carry: GigCarry | null = null;
let _carryPlayback: CarryPlayback | null = null;
let _heldSinceMs: number | null = null;
let _carryStarted = false;
/** GIGLEAVE-16473: the park was asked for by "keep the set playing", not by a backstage destination. */
let _kept = false;

// ----- route classes -------------------------------------------------------

function _isPracticeRoutePath(pathname: string): boolean {
	return pathname === '/practice' || pathname.startsWith('/practice/');
}

/** True for a route that takes the engine from Gig on mount (Gig, Player, Practice). */
export function routeOwnsGigEngine(pathname: string): boolean {
	return (
		isPerformanceRoutePath(pathname) ||
		isTrackifyRoutePath(pathname) ||
		_isPracticeRoutePath(pathname)
	);
}

/** True when leaving Gig for `pathname` keeps the engine playing. `null` is a
 * document unload (window close, reload): nothing survives that. */
export function gigExitKeepsEngine(pathname: string | null): boolean {
	if (pathname === null) return false;
	if (isLibraryWorkspaceRoutePath(pathname) || isSecondScreenRoutePath(pathname)) return false;
	return !routeOwnsGigEngine(pathname);
}

/** The grace a Gig URL's search asks for; LIBRARY_HOLD_GRACE_MS when it names none. */
export function libraryGraceMsFromSearch(search: string): number {
	const raw = new URLSearchParams(search).get(LIBRARY_GRACE_PARAM);
	if (raw === null) return LIBRARY_HOLD_GRACE_MS;
	const value = Number(raw);
	if (raw.trim() === '' || !Number.isInteger(value) || value < 0) {
		throw new Error(`${LIBRARY_GRACE_PARAM} must be a whole number of ms, got "${raw}"`);
	}
	return value;
}

// ----- leaving Gig ---------------------------------------------------------

function _clearTimer(): void {
	if (_timer !== null) _timers.clearTimeout(_timer);
	_timer = null;
}

function _release(plan: GigExitPlan): void {
	_clearTimer();
	_kept = false;
	_state = 'released';
	_plan = null;
	_heldSinceMs = null;
	plan.teardown();
}

function _holdForLibrary(plan: GigExitPlan): GigExit {
	_carry = plan.readCarry();
	// A grace of 0 disposes at once; a pause racing that disposal fails with a user-facing error.
	if (plan.graceMs === 0) {
		_release(plan);
		return 'held';
	}
	if (_carry !== null && plan.handOver !== undefined) void plan.handOver(_carry);
	else plan.pauseDecks();
	_state = 'held';
	_plan = plan;
	_heldSinceMs = _timers.now();
	_timer = _timers.setTimeout(() => {
		_timer = null;
		if (_state === 'held' && _plan === plan) _release(plan);
	}, plan.graceMs);
	return 'held';
}

function _settle(destination: string | null, plan: GigExitPlan): GigExit {
	_state = 'none';
	_kept = false;
	_plan = null;
	if (destination !== null && isLibraryWorkspaceRoutePath(destination))
		return _holdForLibrary(plan);
	if (destination !== null && isTrackifyRoutePath(destination)) {
		_carry = plan.readCarry();
		// PERFMODE-16543: the engine stays up until the light player has the
		// track, so the handover can read the deck's audio and fade the master.
		if (_carry !== null && plan.handOver !== undefined) {
			void plan.handOver(_carry).finally(() => plan.teardown());
		} else plan.teardown();
		// #16213: a return restores Gig's kept config; Player's mount takes the carry,
		// so the Player's track lands on no Gig deck.
		_state = 'released';
		return 'handed-over';
	}
	if (destination !== null && routeOwnsGigEngine(destination)) return 'handed-over';
	plan.teardown();
	return 'torn-down';
}

/** Gig's unmount: park, hold, hand over or tear down by destination.
 * `keepPlaying` (GIGLEAVE-16473) parks it for any destination a page can
 * share with the engine; a document unload still tears down. */
export function leaveGig(
	destination: string | null,
	plan: GigExitPlan,
	timers: GigParkTimers = _defaultTimers,
	keepPlaying = false
): GigExit {
	_clearTimer();
	_timers = timers;
	_carry = null;
	_carryStarted = false;
	_carryPlayback = null;
	_kept = false;
	if (keepPlaying && destination !== null && !routeOwnsGigEngine(destination)) {
		_state = 'parked';
		_plan = plan;
		_kept = true;
		return 'parked';
	}
	if (gigExitKeepsEngine(destination)) {
		_state = 'parked';
		_plan = plan;
		return 'parked';
	}
	return _settle(destination, plan);
}

/** PRACTICE-16545: Practice's unmount. True when `destination` is Library or
 * Player: Practice's playing track is handed to the light player (Library's
 * mount starts it once, Player's takes it), and `plan.teardown` runs once the
 * handover settles. False (nothing done) for any other destination. */
export function leavePracticeForLightPlayer(
	destination: string | null,
	plan: GigExitPlan
): boolean {
	if (destination === null) return false;
	if (!isLibraryWorkspaceRoutePath(destination) && !isTrackifyRoutePath(destination)) return false;
	_state = 'none';
	_plan = null;
	_carryStarted = false;
	_carryPlayback = null;
	_carry = plan.readCarry();
	if (_carry !== null && plan.handOver !== undefined) {
		void plan.handOver(_carry).finally(() => plan.teardown());
	} else plan.teardown();
	return true;
}

/** Every completed navigation: settle a parked Gig once the app lands
 * somewhere that is not backstage. A return to Gig is Gig's own reclaim. */
export function settleParkedGigEngine(pathname: string): void {
	const plan = _plan;
	if (_state !== 'parked' || plan === null || isPerformanceRoutePath(pathname)) return;
	// GIGLEAVE-16473: a kept set plays on anywhere but a route that takes the engine.
	if (_kept ? !routeOwnsGigEngine(pathname) : gigExitKeepsEngine(pathname)) return;
	_settle(pathname, plan);
}

// ----- coming back ---------------------------------------------------------

/** Gig's mount: claim whatever the last exit left. Synchronous, before any await. */
export function reclaimGig(): GigReclaim {
	const state = _state;
	const carry = _carry;
	_clearTimer();
	_state = 'none';
	_plan = null;
	_heldSinceMs = null;
	_carry = null;
	_carryStarted = false;
	_kept = false;
	if (state === 'parked' || state === 'held') return { kind: 'live', carry };
	if (state === 'released') return { kind: 'restore', carry };
	return { kind: 'none' };
}

/** Player's mount: the track Gig's master deck was playing, once. */
export function takeGigCarry(): GigCarry | null {
	const carry = _carry;
	_carry = null;
	return carry;
}

/** Library's mount: the carried track to start, once per exit; the carry
 * itself stays for a return to Gig. */
export function takeCarryToStart(): GigCarry | null {
	if (_carry === null || _carryStarted) return null;
	_carryStarted = true;
	return _carry;
}

export function registerCarryPlayback(playback: CarryPlayback | null): void {
	_carryPlayback = playback;
}

/** The library playback of `stable_id`, if it is still the carried track. */
export function carryPlaybackFor(stable_id: string): CarryPlayback | null {
	return _carryPlayback !== null && _carryPlayback.stable_id === stable_id ? _carryPlayback : null;
}

// ----- probes and tests ----------------------------------------------------

export function gigEngineParked(): boolean {
	return _state === 'parked';
}

/** GIGLEAVE-16473: Gig was left with "keep the set playing" and has not been returned to. */
export function gigSetKeptPlaying(): boolean {
	return _state === 'parked' && _kept;
}

/** Agent-readable hold state (the library idle probe publishes it). */
export function readGigHold(): { state: GigHoldState; remaining_ms: number | null } {
	if (_state !== 'held' || _plan === null || _heldSinceMs === null) {
		return { state: _state, remaining_ms: null };
	}
	return {
		state: _state,
		remaining_ms: Math.max(0, _plan.graceMs - (_timers.now() - _heldSinceMs))
	};
}

/** Test-only. */
export function resetGigEngineParkForTest(): void {
	_clearTimer();
	_state = 'none';
	_plan = null;
	_timers = _defaultTimers;
	_carry = null;
	_carryPlayback = null;
	_heldSinceMs = null;
	_carryStarted = false;
	_kept = false;
}
