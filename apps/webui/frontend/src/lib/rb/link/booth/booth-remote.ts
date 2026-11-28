/**
 * Shared booth, local input: what one local command on a booth deck becomes (BOOTH-CONTRACT.md
 * "Messages", slice S2 `booth-mirror`). Pure decisions; `booth-mirror.svelte.ts` does the effects.
 *
 * While the booth is live every deck is a booth deck. A local input then becomes:
 * - a DISCRETE op (load, play, pause, cue, seek, hot cue, loop, loop exit) proposed into the ordered log and
 *   never run locally at input time: both laptops run it when it COMMITS (`booth-apply.ts`), so the
 *   audio laptop renders it and the control laptop's local cue render follows it;
 * - a CONTINUOUS control (tempo, trim, EQ, filter, fader, crossfader, master, jog bend) sent to
 *   this laptop's engine AND run locally, so the knob stays where the hand put it. On the
 *   control laptop that local run is inaudible in the room: its room output (the Speakers switch)
 *   is off by default, while EQ/filter/trim still shape its headphone cue;
 * - a REFUSAL with a reason the UI shows: the unit is held by the other DJ, locked by the turn
 *   lock, unheld (grab it first), not carried by the booth yet, or no Link clock to stamp it.
 * Local-only commands (headphone cue, UI preferences) pass through untouched.
 *
 * Wire types come from `booth-protocol.ts` (the engine's shapes); the engine stamps cseq and
 * Link time on each control (contract v3), so a control here is only {unit, ctl, value}.
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 B2BBOOTH-20 control laptop input on a booth deck becomes an op or a control, never a main-output render.
 *     [if] PLAY on a held deck [then] a play op at Link now from the deck position, no local play
 *     [if] a fader move on a held strip [then] a fader control, run locally under the silent main
 *     [if] the booth is off [then] the command is local, untouched
 *   ✔︎ ✅ 🎯 B2BBOOTH-22 a unit held by the other side ignores local input, with a reason.
 *     [if] the partner holds it [then] held_by_partner; turn-locked: locked; unheld: not_held + grab hint
 *     [if] there is no Link clock [then] no_link_clock
 *     [if] this side holds it [then] it passes, locked or not
 *   ✔︎ ✅ 🎯 B2BBOOTH-23 deck commands the booth does not carry are refused, never rendered alone.
 *     [if] beat jump, key nudge, unload, assign, beat sync, stems on a booth deck [then] not_mapped
 *     [if] AutoPlay, rescue or beat FX while live [then] not_mapped
 *     [if] an empty hot cue slot is triggered [then] not_mapped naming the slot
 *   ✔︎ ✅ 🎯 B2BBOOTH-34 trim and loop exit travel (S1b added `trim` and `loop_off`).
 *     [if] the TRIM knob moves on a held strip [then] a `trim` control on that strip
 *     [if] a loop exits on a held deck [then] a `loop_off` op is proposed, never run locally
 *     [if] the partner holds the deck [then] the loop exit is refused held_by_partner
 *   ✔︎ ✅ 🎯 B2BBOOTH-29 a jog bend is a pitch_bend control on the deck unit.
 *     [if] the partner holds the deck [then] the bend is refused held_by_partner
 *   ✔︎ ✅ 🎯 B2BBOOTH-112 a transport op is stamped ahead by this laptop's time to audible plus a partner margin.
 *     [if] PLAY, pause, seek or a hot cue is proposed [then] at_link_us is Link now plus transportLeadUs(deck)
 *     [if] CUE is proposed [then] at_link_us is Link now (it applies on arrival)
 *   ✔︎ B2BBOOTH-120 a load onto ANY deck goes to the engine, which grabs the deck first ("anyone grabs any deck").
 *     [if] the DJ loads onto a deck the partner holds or nobody holds [then] propose_load (the engine asks or grants, then loads)
 *     [if] the turn lock covers that deck [then] refused locked, nothing proposed
 *     [if] play (not load) on a deck the partner holds [then] still held_by_partner
 *     [if] the library's "Load onto deck N" runs (load_play_intent, the replace unload, then load) [then] the
 *       intent stays local, the replace unload is dropped (the booth load replaces the track), the load is proposed
 *     [if] a standalone unload (no refuseIfMaster) [then] still not_mapped
 *   ✔︎ B2BBOOTH-123 a deck op while this DJ's own load is in flight on that deck goes to the engine, which holds it.
 *     [if] PLAY right after a load onto the partner's deck (double-click) [then] proposed, the engine plays it after the grant
 *     [if] the turn lock covers the deck [then] still refused locked
 *     [if] no load of this DJ's is in flight there [then] still held_by_partner
 *   ✔︎ ✅ 🎯 B2BBOOTH-111 a local deck setting is not a booth op.
 *     [if] the pitch range changes on a booth deck [then] it is local, whoever holds the deck
 *     [if] beat sync, key sync or master tempo changes [then] still refused not_mapped
 */

import type { DeckId } from '$lib/rb/deck-slots';
import type { HotCueSlot } from '$lib/rb/hot-cue-types';
import type { PerformanceCommand } from '$lib/rb/performance-ipc.svelte';

import { boothMsToFrames } from './booth-display';
import { BOOTH_UNITS, type BoothOp, type BoothSide, type BoothUnit } from './booth-protocol';

// ------------------------------------------------------------------ wire types

export type { BoothRole, BoothSide, BoothTrack, BoothUnit } from './booth-protocol';
export { BOOTH_UNITS } from './booth-protocol';

/** The continuous controls this laptop drives and applies, in table order (the engine's
 * `CTL_NAME_RE`, fx.<slot> apart). `jog` and `fx.*` are on the wire but have no engine to drive
 * yet (no scratch engine; FX not wired), see booth-apply. `trim` arrived with S1b. */
export type BoothCtl =
	| 'tempo'
	| 'pitch_bend'
	| 'jog'
	| 'trim'
	| 'eq.low'
	| 'eq.mid'
	| 'eq.high'
	| 'filter'
	| 'fader'
	| 'xfader'
	| 'master_gain';
export const BOOTH_CTLS: readonly BoothCtl[] = [
	'tempo',
	'pitch_bend',
	'jog',
	'trim',
	'eq.low',
	'eq.mid',
	'eq.high',
	'filter',
	'fader',
	'xfader',
	'master_gain'
];

/** A control as this laptop sends it: the engine stamps cseq and Link time (contract v3). */
export interface BoothControlInput {
	unit: BoothUnit;
	ctl: BoothCtl;
	value: number;
}

/** A partner's control as the engine pushes it (`booth-protocol` BoothControl, narrowed to what
 * applying reads). */
export interface BoothControl {
	unit: BoothUnit;
	ctl: BoothCtl | `fx.${string}`;
	value: number;
	cseq: number;
	at_link_us: number;
}

type DeckOpOf<K extends BoothOp['op']> = Extract<BoothOp, { op: K }>;
export type BoothDeckOp = DeckOpOf<
	'play' | 'pause' | 'cue' | 'seek' | 'hotcue' | 'loop' | 'loop_off'
>;
export type { BoothOp };

// ------------------------------------------------------------------ decisions

export interface BoothUnitView {
	holder: BoothSide | null;
	locked: boolean;
}

export interface BoothInputView {
	live: boolean;
	/** This laptop's side, null before the engine names it (never live then). */
	side: BoothSide | null;
	/** Link host time now (us), or null before the first clock ping. */
	nowLinkUs: number | null;
	/** B2BBOOTH-112: how far ahead (us) a transport op on `deck` is stamped, so both laptops can start
	 * it at that instant: this laptop's own time to audible plus a margin for the partner. */
	transportLeadUs(deck: DeckId): number;
	unit(unit: BoothUnit): BoothUnitView;
	/** B2BBOOTH-123: whether this page's own load onto `deck` is still waiting on the engine (its grab). */
	loadInFlight(deck: DeckId): boolean;
	/** This laptop's deck position now, ms (what a positioned op starts from). */
	deckPositionMs(deck: DeckId): number;
	/** The deck's hot cue position, ms, or null for an empty slot. */
	hotCueMs(deck: DeckId, slot: HotCueSlot): number | null;
}

export type BoothRefusalReason =
	'held_by_partner' | 'locked' | 'not_held' | 'not_mapped' | 'no_link_clock';

export type BoothInputDecision =
	| { kind: 'local' }
	/** B2BBOOTH-120: consumed without running: the library's replace-before-load unload (the booth load replaces). */
	| { kind: 'drop' }
	| {
			kind: 'refuse';
			unit: BoothUnit | null;
			reason: BoothRefusalReason;
			detail: string;
			grab: BoothUnit | null;
	  }
	| { kind: 'propose'; op: BoothDeckOp }
	| { kind: 'propose_load'; deck: DeckId; stable_id: string }
	| { kind: 'control'; unit: BoothUnit; ctl: BoothCtl; value: number };

const NOT_MAPPED = 'not implemented - see PARITY-TODO';

/** Deckless commands that would drive booth decks; refused while live. */
const DECKLESS_BOOTH_COMMANDS: ReadonlySet<PerformanceCommand['type']> = new Set([
	'autoplay',
	'auto_play_next_arm',
	'auto_play_next_cancel',
	'auto_play_two_track',
	'rescue_resume',
	'rescue_stop_all',
	'beat_fx',
	'analysis_source'
]);

/** Deck-scoped commands that stay local: the headphone cue bus is never sent, and the pitch RANGE
 * only scales this laptop's tempo slider (the ratio itself travels as the `tempo` control), so it is a
 * local deck setting, not a booth op (B2BBOOTH-111; session restore sets it on every deck). */
const LOCAL_DECK_COMMANDS: ReadonlySet<PerformanceCommand['type']> = new Set([
	'channel_cue',
	'pitch_range',
	'load_play_intent',
	// OJ3: a take-me-there jump to a deck only moves this laptop's screen.
	'view_open'
]);

export const deckUnit = (deck: DeckId): BoothUnit => `deck:${deck}` as BoothUnit;
export const stripUnit = (deck: DeckId): BoothUnit => `strip:${deck}` as BoothUnit;

function _refuse(
	unit: BoothUnit | null,
	reason: BoothRefusalReason,
	detail: string,
	grab: BoothUnit | null = null
): BoothInputDecision {
	return { kind: 'refuse', unit, reason, detail, grab };
}

/** The lease gate: null when this side may drive `unit`, else the refusal. */
function _leaseRefusal(view: BoothInputView, unit: BoothUnit): BoothInputDecision | null {
	const { holder, locked } = view.unit(unit);
	if (view.side !== null && holder === view.side) return null;
	if (locked)
		return _refuse(unit, 'locked', `${unit} is locked to the ${holder ?? 'other'} DJ's turn`);
	if (holder === null) return _refuse(unit, 'not_held', `${unit} is not held: grab it first`, unit);
	return _refuse(unit, 'held_by_partner', `${unit} is held by the ${holder}`);
}

function _clockRefusal(view: BoothInputView, unit: BoothUnit): BoothInputDecision | null {
	return view.nowLinkUs === null
		? _refuse(unit, 'no_link_clock', `${unit}: no Link clock yet to stamp the input`)
		: null;
}

/** The transport ops both laptops run at their `at_link_us` (B2BBOOTH-112); `cue` applies on arrival. */
const TIMED_OPS: ReadonlySet<string> = new Set(['play', 'pause', 'seek', 'hotcue']);

/** B2BBOOTH-123: the lease gate for a deck op, which passes while this page's own load there is in flight
 * (the engine holds the op until that grab resolves) unless the turn lock covers the deck. */
function _deckLeaseRefusal(view: BoothInputView, deck: DeckId): BoothInputDecision | null {
	const unit = deckUnit(deck);
	if (view.loadInFlight(deck) && !view.unit(unit).locked) return null;
	return _leaseRefusal(view, unit);
}

function _positioned(
	view: BoothInputView,
	op: 'play' | 'pause' | 'cue' | 'seek' | 'hotcue',
	deck: DeckId,
	positionMs: number
): BoothInputDecision {
	const unit = deckUnit(deck);
	const refused = _deckLeaseRefusal(view, deck) ?? _clockRefusal(view, unit);
	if (refused !== null) return refused;
	const lead = TIMED_OPS.has(op) ? view.transportLeadUs(deck) : 0;
	return {
		kind: 'propose',
		op: {
			op,
			deck,
			at_link_us: Math.round((view.nowLinkUs as number) + lead),
			pos_frames: boothMsToFrames(positionMs)
		}
	};
}

function _control(
	view: BoothInputView,
	unit: BoothUnit,
	ctl: BoothCtl,
	value: number
): BoothInputDecision {
	return (
		_leaseRefusal(view, unit) ?? _clockRefusal(view, unit) ?? { kind: 'control', unit, ctl, value }
	);
}

export function decideBoothInput(
	view: BoothInputView,
	command: PerformanceCommand
): BoothInputDecision {
	if (!view.live) return { kind: 'local' };
	switch (command.type) {
		case 'play':
			return _positioned(
				view,
				command.playing ? 'play' : 'pause',
				command.deck,
				view.deckPositionMs(command.deck)
			);
		case 'cue':
			return _positioned(view, 'cue', command.deck, view.deckPositionMs(command.deck));
		case 'seek':
		case 'waveform_seek':
			return _positioned(view, 'seek', command.deck, command.position_ms);
		case 'hot_cue_trigger': {
			const ms = view.hotCueMs(command.deck, command.slot);
			if (ms === null)
				return _refuse(
					deckUnit(command.deck),
					'not_mapped',
					`hot cue ${command.slot} on deck ${command.deck} is empty here: ${NOT_MAPPED}`
				);
			return _positioned(view, 'hotcue', command.deck, ms);
		}
		case 'loop': {
			if (command.loop === null) {
				const unit = deckUnit(command.deck);
				return (
					_leaseRefusal(view, unit) ?? {
						kind: 'propose',
						op: { op: 'loop_off', deck: command.deck }
					}
				);
			}
			const decision = _positioned(view, 'seek', command.deck, view.deckPositionMs(command.deck));
			if (decision.kind !== 'propose' || decision.op.op !== 'seek') return decision;
			const { deck, at_link_us, pos_frames } = decision.op;
			const loop = {
				in: boothMsToFrames(command.loop.in_ms),
				out: boothMsToFrames(command.loop.out_ms)
			};
			return { kind: 'propose', op: { op: 'loop', deck, at_link_us, pos_frames, loop } };
		}
		case 'load': {
			// B2BBOOTH-120: the engine grabs the deck for this DJ (at once, or after the holder's 1 s), then loads.
			// (The library's replace-before-load `unload` is dropped below in its own case.)
			const { holder, locked } = view.unit(deckUnit(command.deck));
			if (locked && holder !== view.side) {
				return _refuse(
					deckUnit(command.deck),
					'locked',
					`deck:${command.deck} is locked to the ${holder ?? 'other'} DJ's turn`
				);
			}
			return { kind: 'propose_load', deck: command.deck, stable_id: command.stable_id };
		}
		case 'unload':
			// B2BBOOTH-120: the library's "Load onto deck N" unloads an occupied deck before its load (refuseIfMaster);
			// in the booth the load op itself replaces the deck's track, so that prelude is dropped, never run locally.
			if (command.refuseIfMaster === true) return { kind: 'drop' };
			break;
		case 'tempo':
			return _control(view, deckUnit(command.deck), 'tempo', command.ratio);
		case 'trim':
			return _control(view, stripUnit(command.deck), 'trim', command.value);
		case 'eq':
			return _control(view, stripUnit(command.deck), `eq.${command.band}`, command.value);
		case 'filter':
			return _control(view, stripUnit(command.deck), 'filter', command.value);
		case 'fader':
			return _control(view, stripUnit(command.deck), 'fader', command.value);
		case 'crossfader':
			return _control(view, 'xfader', 'xfader', command.value);
		case 'master_volume':
			return _control(view, 'master', 'master_gain', command.value);
		default:
			break;
	}
	if (DECKLESS_BOOTH_COMMANDS.has(command.type))
		return _refuse(
			null,
			'not_mapped',
			`${command.type} while the shared booth is live: ${NOT_MAPPED}`
		);
	if ('deck' in command && !LOCAL_DECK_COMMANDS.has(command.type)) {
		// A command for every deck at once (`deck: 'all'`) names no single booth unit.
		const unit = command.deck === 'all' ? null : deckUnit(command.deck);
		return _refuse(
			unit,
			'not_mapped',
			`${command.type} on booth deck ${command.deck}: ${NOT_MAPPED}`
		);
	}
	return { kind: 'local' };
}

/** A jog bend (the `jog` tempo offset) on a booth deck: a pitch_bend control. */
export function decideBoothBend(
	view: BoothInputView,
	deck: DeckId,
	offset: number
): BoothInputDecision {
	if (!view.live) return { kind: 'local' };
	return _control(view, deckUnit(deck), 'pitch_bend', offset);
}

// ------------------------------------------------------------------ table indexes

export function boothUnitIndex(unit: string): number {
	const i = (BOOTH_UNITS as readonly string[]).indexOf(unit);
	if (i < 0) throw new RangeError(`booth: unknown unit ${unit}`);
	return i;
}

export function boothCtlIndex(ctl: string): number {
	const i = (BOOTH_CTLS as readonly string[]).indexOf(ctl);
	if (i < 0) throw new RangeError(`booth: unknown ctl ${ctl}`);
	return i;
}
