/**
 * Shared booth, applying: committed ops and received controls become exactly the commands a local
 * click sends (BOOTH-CONTRACT.md "Messages", slice S2 `booth-mirror`). Pure planning;
 * `booth-mirror.svelte.ts` dispatches each command through performance-ipc's own dispatcher
 * (`dispatchBoothAppliedCommand`, the same `_dispatchUnknown` a UI click and an agent order use).
 *
 * The audio laptop runs every plan to its main output. The control laptop runs the same plans on
 * its local decks, which feed only its headphone cue (its main output is silent for booth decks),
 * and the position lock keeps them on the audio laptop's positions.
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 B2BBOOTH-21 committed ops and controls drive the engine as a local click does.
 *     [if] a play op commits from where the deck sits (within 1 ms) [then] the local PLAY, at its start time
 *     [if] it commits from over 1 ms away [then] an exact (unquantized) seek there, then PLAY
 *     [if] a fader control arrives [then] the fader command a local fader sends
 *   ✔︎ ✅ 🎯 B2BBOOTH-112 committed transport happens at its at_link_us, not on arrival (contract exception 1).
 *     [if] at_link_us is ahead of the engine's schedule time [then] play starts at exactly that context time from the committed position
 *     [if] it has passed [then] the earliest start, the position moved on by lateness x rate, counted late
 *     [if] pause, seek or hot cue commits [then] the click's command, issued so it lands when at_link_us is heard
 *   ✔︎ ✅ 🎯 B2BBOOTH-34 trim and loop exit apply as the local knob and loop button do.
 *     [if] a committed loop_off [then] exactly the local loop-exit command
 *     [if] a trim control arrives on a strip [then] the trim command a local TRIM knob sends
 *   ✔︎ ✅ 🎯 B2BBOOTH-28 the newest control wins per (unit, ctl).
 *     [if] cseq 1 arrives after cseq 2 on one pair [then] it is dropped and counted
 *     [if] another pair arrives [then] it keeps its own counter
 */

import { DECK_IDS } from '$lib/player/constants';
import type { DeckId } from '$lib/rb/deck-slots';
import type { PerformanceCommand } from '$lib/rb/performance-ipc.svelte';

import { boothFramesToMs } from './booth-display';
import {
	BOOTH_CTLS,
	BOOTH_UNITS,
	boothCtlIndex,
	boothUnitIndex,
	type BoothControl,
	type BoothOp,
	type BoothTrack
} from './booth-remote';

/** A committed play from further than this off the deck's own position seeks there first (exactly:
 * the start position is already the committed one, so a grid snap would move it off). */
export const BOOTH_PLAY_POS_TOLERANCE_MS = 1;
/** A late op starts this long after the engine's own schedule time, so the seek that precedes it has
 * run before the start it was placed for (B2BBOOTH-112). */
export const BOOTH_LATE_APPLY_LEAD_MS = 10;

function command(c: PerformanceCommand): BoothApplyStep {
	return { kind: 'command', command: c };
}

export type BoothApplyStep =
	| { kind: 'command'; command: PerformanceCommand }
	| { kind: 'bend'; deck: DeckId; offset: number }
	| { kind: 'resolve_load'; deck: DeckId; track: BoothTrack }
	/** B2BBOOTH-112: start `deck` at `pos_ms` at Link time `at_link_us` (`planTimedPlay` places it). */
	| { kind: 'timed_play'; deck: DeckId; at_link_us: number; pos_ms: number }
	/** B2BBOOTH-112: run `step` so it lands when `at_link_us` is heard, or now when that has passed. */
	| { kind: 'at'; deck: DeckId; at_link_us: number; step: BoothApplyStep }
	/** An exact seek past the quantize grid (the position lock's own seek). */
	| { kind: 'lock_seek'; deck: DeckId; ms: number }
	| { kind: 'unsupported'; detail: string };

/** The audio clock a committed transport op is placed on (contract page-side exception 1). */
export interface BoothTransportClock {
	/** The Link time (us) of the instant heard at the output now, and the context time heard then (s). */
	heardNowLinkUs: number;
	heardNowContextSec: number;
	/** The context time (s) a transport change issued now takes effect on the deck (the engine's schedule time). */
	landingContextSec: number;
}

export interface BoothTransportTiming {
	/** The context time (s) the op takes effect. */
	startContextSec: number;
	/** Where the deck is at that instant, ms. */
	posMs: number;
	/** How far past `at_link_us` it lands, ms; 0 when on time. */
	lateMs: number;
}

/** Place a committed `at_link_us` / position on this laptop's audio clock: on time when the instant is
 * still at or after the earliest start (schedule time + apply lead), else at the earliest start with
 * the position moved on by the lateness at `rate`. Compared in whole microseconds of Link time. */
export function planTransportTiming(
	atLinkUs: number,
	posMs: number,
	rate: number,
	clock: BoothTransportClock
): BoothTransportTiming {
	const earliestLinkUs = Math.round(
		clock.heardNowLinkUs +
			(clock.landingContextSec - clock.heardNowContextSec) * 1e6 +
			BOOTH_LATE_APPLY_LEAD_MS * 1000
	);
	if (atLinkUs >= earliestLinkUs) {
		return {
			startContextSec: clock.heardNowContextSec + (atLinkUs - clock.heardNowLinkUs) / 1e6,
			posMs,
			lateMs: 0
		};
	}
	const lateMs = (earliestLinkUs - atLinkUs) / 1000;
	return {
		startContextSec: clock.heardNowContextSec + (earliestLinkUs - clock.heardNowLinkUs) / 1e6,
		posMs: posMs + lateMs * rate,
		lateMs
	};
}

/** A timed play's steps: an exact seek when the deck sits over the tolerance off the start position,
 * then PLAY at the start context time. `rate` is the deck's tempo ratio, `deckMs` where it sits now. */
export function planTimedPlay(
	step: Extract<BoothApplyStep, { kind: 'timed_play' }>,
	clock: BoothTransportClock,
	rate: number,
	deckMs: number
): { steps: BoothApplyStep[]; lateMs: number } {
	const timing = planTransportTiming(step.at_link_us, step.pos_ms, rate, clock);
	const play = command({
		type: 'play',
		deck: step.deck,
		playing: true,
		start_at_context_sec: timing.startContextSec
	});
	const seek: BoothApplyStep[] =
		Math.abs(deckMs - timing.posMs) > BOOTH_PLAY_POS_TOLERANCE_MS
			? [{ kind: 'lock_seek', deck: step.deck, ms: timing.posMs }]
			: [];
	return { steps: [...seek, play], lateMs: timing.lateMs };
}

function _deck(value: unknown): DeckId {
	if (!(DECK_IDS as readonly unknown[]).includes(value))
		throw new RangeError(`booth apply: deck must be 1..4, got ${String(value)}`);
	return value as DeckId;
}

function _ms(frames: unknown, field: string): number {
	if (typeof frames !== 'number' || !Number.isFinite(frames))
		throw new RangeError(`booth apply: ${field} must be finite, got ${String(frames)}`);
	return boothFramesToMs(frames);
}

function _linkUs(value: unknown): number {
	if (typeof value !== 'number' || !Number.isFinite(value))
		throw new RangeError(`booth apply: at_link_us must be finite, got ${String(value)}`);
	return value;
}

export function planCommittedOp(op: BoothOp): BoothApplyStep[] {
	switch (op.op) {
		case 'play':
			return [
				{
					kind: 'timed_play',
					deck: _deck(op.deck),
					at_link_us: _linkUs(op.at_link_us),
					pos_ms: _ms(op.pos_frames, 'pos_frames')
				}
			];
		case 'pause': {
			const deck = _deck(op.deck);
			return [
				{
					kind: 'at',
					deck,
					at_link_us: _linkUs(op.at_link_us),
					step: command({ type: 'play', deck, playing: false })
				}
			];
		}
		case 'cue':
			return [command({ type: 'cue', deck: _deck(op.deck) })];
		case 'seek':
		case 'hotcue': {
			const deck = _deck(op.deck);
			return [
				{
					kind: 'at',
					deck,
					at_link_us: _linkUs(op.at_link_us),
					step: command({ type: 'seek', deck, position_ms: _ms(op.pos_frames, 'pos_frames') })
				}
			];
		}
		case 'loop': {
			const deck = _deck(op.deck);
			return [
				command({
					type: 'loop',
					deck,
					loop: { in_ms: _ms(op.loop.in, 'loop.in'), out_ms: _ms(op.loop.out, 'loop.out') }
				})
			];
		}
		case 'loop_off':
			return [command({ type: 'loop', deck: _deck(op.deck), loop: null })];
		case 'load':
			return [{ kind: 'resolve_load', deck: _deck(op.deck), track: op.track }];
		case 'grab':
		case 'yield':
		case 'refuse':
		case 'release':
		case 'locked':
		case 'onair':
		case 'setting':
		case 'end':
		case 'ready':
			return [];
		default: {
			const _exhaustive: never = op;
			throw new Error(`booth apply: unhandled op ${String((_exhaustive as { op?: unknown }).op)}`);
		}
	}
}

function _unitDeck(control: BoothControl, prefix: 'deck' | 'strip'): DeckId {
	const [kind, id] = control.unit.split(':');
	if (kind !== prefix)
		throw new RangeError(
			`booth apply: ctl ${control.ctl} needs a ${prefix} unit, got ${control.unit}`
		);
	return _deck(Number(id));
}

function _onUnit(control: BoothControl, unit: 'xfader' | 'master'): void {
	if (control.unit !== unit)
		throw new RangeError(`booth apply: ctl ${control.ctl} needs unit ${unit}, got ${control.unit}`);
}

export function planControl(control: BoothControl): BoothApplyStep {
	const value = control.value;
	if (typeof value !== 'number' || !Number.isFinite(value))
		throw new RangeError(`booth apply: control value must be finite, got ${String(value)}`);
	switch (control.ctl) {
		case 'tempo':
			return command({ type: 'tempo', deck: _unitDeck(control, 'deck'), ratio: value });
		case 'pitch_bend':
			return { kind: 'bend', deck: _unitDeck(control, 'deck'), offset: value };
		case 'jog':
			_unitDeck(control, 'deck');
			return {
				kind: 'unsupported',
				detail: 'jog (scratch delta frames): Open DJ has no scratch engine; bends ride pitch_bend'
			};
		case 'eq.low':
		case 'eq.mid':
		case 'eq.high':
			return command({
				type: 'eq',
				deck: _unitDeck(control, 'strip'),
				band: control.ctl.slice(3) as 'low' | 'mid' | 'high',
				value
			});
		case 'trim':
			return command({ type: 'trim', deck: _unitDeck(control, 'strip'), value });
		case 'filter':
			return command({ type: 'filter', deck: _unitDeck(control, 'strip'), value });
		case 'fader':
			return command({ type: 'fader', deck: _unitDeck(control, 'strip'), value });
		case 'xfader':
			_onUnit(control, 'xfader');
			return command({ type: 'crossfader', value });
		case 'master_gain':
			_onUnit(control, 'master');
			return command({ type: 'master_volume', value });
		default:
			if (control.ctl.startsWith('fx.'))
				return {
					kind: 'unsupported',
					detail: `${control.ctl}: booth FX are not wired (not implemented - see PARITY-TODO)`
				};
			throw new RangeError(`booth apply: unknown ctl ${control.ctl}`);
	}
}

export interface BoothControlApplier {
	/** True when `control` is newer than the last accepted on its (unit, ctl). */
	accept(control: BoothControl): boolean;
	/** True when nothing newer than `control` was accepted on its (unit, ctl) since (S2c: a
	 * catch-up value is not applied over a live one that arrived during the rebuild). */
	isNewest(control: BoothControl): boolean;
	dropped(): number;
	reset(): void;
}

/** Newest-wins by cseq per (unit, ctl), in one preallocated table (no allocation per control). */
export function createControlApplier(): BoothControlApplier {
	const newest = new Float64Array(BOOTH_UNITS.length * (BOOTH_CTLS.length + 1));
	let dropped = 0;
	const slot = (control: BoothControl): number => {
		const ctl = control.ctl.startsWith('fx.') ? BOOTH_CTLS.length : boothCtlIndex(control.ctl);
		return boothUnitIndex(control.unit) * (BOOTH_CTLS.length + 1) + ctl;
	};
	return {
		accept(control) {
			const i = slot(control);
			if (control.cseq <= newest[i]) {
				dropped += 1;
				return false;
			}
			newest[i] = control.cseq;
			return true;
		},
		isNewest(control) {
			return control.cseq >= newest[slot(control)];
		},
		dropped() {
			return dropped;
		},
		reset() {
			newest.fill(0);
			dropped = 0;
		}
	};
}
