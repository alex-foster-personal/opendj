/**
 * Shared booth mirror: binds the booth store to the audio engine and performance-ipc (slice S2
 * `booth-mirror`, BOOTH-CONTRACT.md "The model", "Messages", "Frontend modules"). The only
 * booth module that touches the two hotspots, and only through their additive seams:
 * `installPerformanceBoothGate` / `dispatchBoothAppliedCommand` (performance-ipc) and
 * `installBoothBendTap` / the `boothLock` tempo offset (engine).
 *
 * What it does while the booth is live:
 * - EVERY laptop: each local command passes the gate (`booth-remote.ts` decides): discrete ops
 *   are proposed, continuous controls sent and run, refusals carry a reason on
 *   `boothMirrorRefusals`. Committed ops and received controls run through
 *   `dispatchBoothAppliedCommand`, the dispatcher a click uses, in commit order.
 * - AUDIO laptop: a 20 Hz position sample per playing deck (2 Hz, rate 0, per paused loaded
 *   deck) from the audible position at the output timestamp, stamped in Link time.
 * - EVERY laptop renders all four decks through the standard mixer: master, booth and headphone
 *   cue outputs are independent (BOOTH-CONTRACT.md v3 "The model"). The booth sets only a
 *   DEFAULT for this laptop's room output, the Speakers switch (B2BROOM-01, downstream of every
 *   headphone tap): off on the CONTROL (non-audio) laptop, on on the audio laptop or in two
 *   outputs mode, applied on each role edge only, so the DJ can raise it again. Cue volume, cue
 *   mix and the room output are local and never sent.
 * - CONTROL laptop: position samples feed the display (`booth-display.ts`) and lock the local
 *   headphone cue render (`booth-poslock.ts`): trims through the `boothLock` offset, seeks past
 *   40 ms or after a jog.
 *
 * The booth store (S1b, `booth.svelte.ts`: a thin client of this laptop's ENGINE, which holds
 * the booth) is consumed through `BoothMirrorFeed`, a narrow interface `booth-feed.ts` adapts the
 * store to; `booth-wire.svelte.ts` installs the mirror, by import(), when the engine says live.
 * The page-side exceptions to engine authority (contract v3) live here: block scheduling, the
 * position-lock trim/seek, producing position samples. Lease decisions here are only a pre-check
 * against the engine's pushed unit view; the engine's refusal reason is the truth and is shown.
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 B2BBOOTH-20 (binding) control laptop input sends the op or control.
 *     [if] a fader moves on the control laptop [then] the control goes out and the knob stays put
 *     [if] PLAY on an empty booth deck [then] proposed, the engine never called
 *   ✔︎ ✅ 🎯 B2BBOOTH-21 (binding) committed ops and controls run through the click's dispatcher.
 *     [if] a fader control arrives on the audio laptop [then] the mixer moves, nothing is sent back
 *     [if] a committed load cannot resolve yet [then] the deck shows the reason, never another track
 *   ✔︎ ✅ 🎯 B2BBOOTH-25 the audio laptop sends position samples.
 *     [if] it ticks 10 times [then] 10 samples for a playing deck, 1 (rate 0) for a paused one
 *     [if] there is no output timestamp [then] no sample, counted unknown
 *   ✔︎ ✅ 🎯 B2BBOOTH-27 the control laptop's headphone cue render follows the audio laptop.
 *     [if] its local deck is 30 ms ahead [then] a 0.5% slow trim through the boothLock offset
 *     [if] 60 ms off [then] one seek to the audio laptop's position
 *   ✔︎ ✅ 🎯 B2BBOOTH-32 master off never touches cue: the control laptop's room output defaults off.
 *     [if] the control laptop goes live [then] its Speakers switch is set off once, the cue untouched
 *     [if] the DJ turns Speakers back on [then] the booth leaves it until the role changes
 *     [if] two outputs mode or the audio laptop [then] Speakers on
 *   ✔︎ ✅ 🎯 B2BBOOTH-35 the mirror runs on the engine stream (S1b).
 *     [if] a new epoch begins [then] newest-wins starts again (the engine's cseq restarts at 1); a state change does not
 *     [if] a position arrives with clock unknown [then] it is not shown, and counted
 *     [if] the engine has not named a side or role [then] not live: input local, room output untouched
 *   ✔︎ ✅ 🎯 B2BBOOTH-36 the engine's refusal reason shows on the unit the refused op was for.
 *     [if] a proposal is refused at once or later by pid [then] its deck shows the engine's code, marked engine
 *     [if] a refusal names no proposal of ours [then] it shows on `booth`, never a guessed deck
 *   ✔︎ B2BBOOTH-100 (binding) a (re)install rebuilds every deck from the engine's catch-up, once, before live events.
 *     [if] the page reloads with a track loaded and playing in the log [then] that deck is resolved, loaded, positioned and played
 *     [if] a live op arrives that the catch-up already reflects (seq at or below it) [then] it is dropped and counted, never applied twice
 *     [if] a live partner control arrives during the rebuild [then] the catch-up's older value is not applied over it
 *   ✔︎ B2BBOOTH-106 (quality) every received control's hops are kept under ?booth_quality=1.
 *     [if] a partner control arrives with the engine's trace [then] controlHops() has its page, engine, peer, receipt and applied stamps
 *     [if] the param is absent [then] no hook is defined
 *   ✔︎ ✅ 🎯 B2BBOOTH-112 (binding) committed transport runs at its at_link_us on this laptop's audio clock.
 *     [if] a committed play is still ahead of the schedule time [then] it starts at that context time from the committed position, counted on time
 *     [if] it has passed [then] it starts at the earliest time from where it would be by now (exact seek), counted late with its lateness
 *     [if] a committed pause or seek is ahead [then] it is issued so it lands at that instant
 *     [if] there is no audio clock [then] it applies on arrival, counted unknown, never a guessed time
 *   ✔︎ ✅ 🎯 B2BBOOTH-33 quality hook for the S4 instruments, under ?booth_quality=1 only.
 *     [if] the page has ?booth_quality=1 [then] window.__odjBoothQuality.shown(deck) is the drawn playhead in frames
 *     [if] the param is absent [then] nothing is defined
 */

import { DECK_IDS } from '$lib/player/constants';
import { startBackgroundTicker, type Ticker } from '$lib/rb/background-ticker';
import { deckAudioClockPositionMs, deckStates, engine } from '$lib/rb/audio-engine.svelte';
import { installBoothBendTap, linkEnginePort, setDeckTempoOffset } from '$lib/rb/engine-tempo-trim';
import type { DeckId } from '$lib/rb/deck-slots';
import {
	dispatchBoothAppliedCommand,
	installPerformanceBoothGate,
	runPerformanceCommandFromUi,
	type PerformanceBoothVerdict
} from '$lib/rb/performance-ipc.svelte';
import { setRoomSpeakers } from '$lib/rb/link/room-speakers.svelte';
import { boothQualityRequested } from '$lib/rb/link/booth-quality';

import {
	BOOTH_LATE_APPLY_LEAD_MS,
	BOOTH_PLAY_POS_TOLERANCE_MS,
	createControlApplier,
	planCommittedOp,
	planControl,
	planTimedPlay,
	planTransportTiming,
	type BoothApplyStep,
	type BoothTransportClock
} from './booth-apply';
import { boothMsToFrames, createBoothDisplay, type BoothPositionSample } from './booth-display';
import { decidePositionLock, positionLockErrorMs } from './booth-poslock';
import type { BoothTrace } from './booth-protocol';
import { noPartnerDecks, partnerDecksFromLog } from '../partner-decks';
import { publishPartnerDecks } from '../partner-decks.svelte';
import { peerDjName } from '../link-people.svelte';
import { getPairing } from '$lib/components/rb/link/b2b-pairing-api';
import {
	decksToRebuild,
	deckTempo,
	foldBoothDecks,
	planDeckLoad,
	planDeckPosition,
	rebuildAnchor,
	type BoothCatchUp,
	type BoothDeckFold,
	type BoothRebuildAnchor
} from './booth-rebuild';
import {
	decideBoothBend,
	decideBoothInput,
	type BoothControl,
	type BoothControlInput,
	type BoothInputDecision,
	type BoothInputView,
	type BoothOp,
	type BoothRefusalReason,
	type BoothRole,
	type BoothSide,
	type BoothTrack,
	type BoothUnit,
	type BoothUnitView
} from './booth-remote';

/** 20 Hz per playing deck (contract); a paused loaded deck every 10th tick (2 Hz, contract guess). */
export const BOOTH_SAMPLE_MS = 50;
export const BOOTH_PAUSED_SAMPLE_EVERY = 10;
/** The rebuild's seek lead after a reload (the position lock trims whatever it leaves). The lock's
 * own re-seek does not guess: it lands on the engine's schedule time (`seekLandingDelayMs`). */
export const BOOTH_LOCK_SEEK_LATENCY_MS = 20;
/** B2BBOOTH-112, contract guess: a transport op is stamped this far past this laptop's own time to
 * audible (its schedule time plus the late-apply lead), so the partner's commit and push arrive before
 * the instant on a LAN; past it the partner starts late from where it would be, and counts it. */
export const BOOTH_TRANSPORT_MARGIN_MS = 20;

// ---------------------------------------------------------------- the interfaces

export type BoothState = 'off' | 'opening' | 'live' | 'degraded';

export interface BoothFeedSnapshot {
	state: BoothState;
	/** Null until the engine names this laptop's side and role (never live then). */
	side: BoothSide | null;
	role: BoothRole | null;
	two_outputs: boolean;
}

/** The engine's answer to a proposal: its refusal reason, or the pid a later refusal names. */
export interface BoothProposeResult {
	refused: string | null;
	pid: number | null;
}

/** A position sample as the engine pushes it: `clock: 'unknown'` when the partner's time could
 * not be put on this laptop's clock yet (such a sample cannot be placed, so it is not shown). */
export type BoothFeedPosition = BoothPositionSample & { clock?: 'unknown' };

/** What this slice needs from the booth store (`booth-feed.ts` adapts the S1b store to it). */
export interface BoothMirrorFeed {
	snapshot(): BoothFeedSnapshot;
	unit(unit: BoothUnit): BoothUnitView;
	propose(op: BoothOp): Promise<BoothProposeResult>;
	/** The engine stamps cseq and Link time; one in flight per (unit, ctl), newest wins. */
	sendControl(control: BoothControlInput): void;
	sendPosition(sample: BoothPositionSample): void;
	/** What the engine's snapshot left so far this epoch (S2c): read once at install, in the same
	 * task as the listeners are added, so every later event arrives once through them. */
	catchUp(): BoothCatchUp;
	/** Committed ops, in seq order, on both laptops (own ops included), with their seq. */
	onCommitted(cb: (op: BoothOp, seq: number, by: BoothSide) => void): () => void;
	/** Continuous controls received from the other laptop, on this laptop's Link clock, with the
	 * engine's per-hop stamps when it sent them (`trace`, this laptop's clock). */
	onControl(cb: (control: BoothControl, trace?: BoothTrace) => void): () => void;
	/** Position samples received from the audio laptop, on this laptop's Link clock. */
	onPosition(cb: (sample: BoothFeedPosition) => void): () => void;
	/** A new epoch began: every per-epoch counter (cseq, sample order) starts again. */
	onEpoch(cb: () => void): () => void;
	/** The engine refused this laptop's intent; `pid` names a proposal the inviter refused later. */
	onRefusal(cb: (reason: string, pid: number | null) => void): () => void;
	onStateChange(cb: () => void): () => void;
}

export interface BoothDeckPosition {
	/** Audible position, ms. */
	ms: number;
	/** Effective rate; 0 when paused. */
	rate: number;
}

export interface BoothMirrorDeps {
	linkNowUs(): number | null;
	/** Transfer slice: the wire descriptor of one of this laptop's tracks (sha256 and friends). */
	describeTrack(stableId: string): Promise<BoothTrack>;
	/** Transfer slice: the stable_id this laptop loads for a committed track; rejects with the
	 * deck's reason (`resolving`, `receiving NN%`, `not found`). */
	resolveLoad(track: BoothTrack): Promise<string>;
	startTicker(ms: number, run: () => void): Ticker;
	/** The output timestamp: the context time being heard at page time `performanceTime`. */
	outputStamp(): { contextTime: number; performanceTime: number } | null;
	/** The deck's audible position and rate at context time `contextTime`. */
	enginePosition(deck: DeckId, contextTime: number): BoothDeckPosition;
	nowPerfMs(): number;
	setLockTrim(deck: DeckId, offset: number): Promise<void>;
	lockSeek(deck: DeckId, ms: number): Promise<void>;
	/** Output time (ms) from the instant heard NOW until a seek issued now is heard: the engine's
	 * own schedule time for the deck less the context time being heard. Null with no audio clock. */
	seekLandingDelayMs(deck: DeckId): number | null;
	/** The deck's tempo ratio at context time `contextTime`, playing or not (B2BBOOTH-112: a late
	 * start moves the position on at this rate). */
	tempoAt(deck: DeckId, contextTime: number): number;
	/** This laptop's room output (the Speakers switch, B2BROOM-01): local, never sent. */
	setMasterOut(on: boolean): Promise<void>;
}

/** The engine half of the deps; the wiring adds `describeTrack` and `resolveLoad`. `linkNowUs`
 * comes in from the caller: the Link store (`link-session.svelte`) loads only inside the Link
 * chunk, so a static import of it here would pull the whole store into the performance page's
 * first paint (link-tempo.test.mjs, "only the Link chunk statically imports the B2B store"). */
export function engineBoothMirrorDeps(
	linkNowUs: () => number | null
): Omit<BoothMirrorDeps, 'describeTrack' | 'resolveLoad'> {
	return {
		linkNowUs,
		startTicker: startBackgroundTicker,
		outputStamp: linkEnginePort.outputTimestamp,
		enginePosition: (deck, contextTime) => ({
			ms: linkEnginePort.positionSec(deck, contextTime) * 1000,
			rate: deckStates[deck].playing ? linkEnginePort.tempoAt(deck, contextTime) : 0
		}),
		nowPerfMs: () => performance.now(),
		setLockTrim: (deck, offset) => setDeckTempoOffset(deck, 'boothLock', offset),
		lockSeek: (deck, ms) => engine.quantizedSeek(deck, ms, true),
		seekLandingDelayMs: (deck) => {
			const stamp = linkEnginePort.outputTimestamp();
			const landing = linkEnginePort.seekLandingContextSec(deck);
			return stamp === null || landing === null ? null : (landing - stamp.contextTime) * 1000;
		},
		tempoAt: (deck, contextTime) => linkEnginePort.tempoAt(deck, contextTime),
		setMasterOut: setRoomSpeakers
	};
}

// ---------------------------------------------------------------- status

export interface BoothRefusal {
	/** `local`: this page refused before sending (the engine's pushed lease view says no);
	 * `engine`: the engine refused it, `reason` is its code (`not_holder`, `clock_unknown`...). */
	source: 'local' | 'engine';
	reason: BoothRefusalReason | 'describe_failed' | (string & {});
	detail: string;
	grab: BoothUnit | null;
	at_perf_ms: number;
}

/** The latest refusal per unit (`booth` for deckless ones), for the deck to show (S6). */
export const boothMirrorRefusals: Record<string, BoothRefusal> = $state({});

const _counters = {
	proposed: 0,
	controls_sent: 0,
	controls_applied: 0,
	controls_dropped: 0,
	ops_applied: 0,
	apply_errors: 0,
	unsupported: 0,
	samples_sent: 0,
	samples_unknown: 0,
	positions_clock_unknown: 0,
	engine_refusals: 0,
	lock_trims: 0,
	lock_seeks: 0,
	lock_unknown: 0,
	/** Live ops dropped because the install's catch-up already reflected them (seq <= its seq). */
	ops_already_applied: 0,
	rebuild_decks: 0,
	rebuild_controls: 0,
	/** B2BBOOTH-112: committed play, pause, seek and hot cue placed on time, late, or with no audio clock. */
	transport_on_time: 0,
	transport_late: 0,
	transport_unknown: 0,
	/** The largest lateness of a late transport op this install, ms (0.1 ms steps). */
	transport_late_ms_max: 0,
	/** B2BBOOTH-124: ready reports this (audio) page sent its engine, and how many the engine refused. */
	ready_sent: 0,
	ready_refused: 0,
	/** #16199: queued applications dropped because the mirror uninstalled or a new epoch began. */
	ops_cancelled: 0
};
type MirrorCounters = typeof _counters;

/** The install's catch-up rebuild (S2c): `none` when the catch-up held no track and no control. */
interface RebuildStatus {
	/** `cancelled`: the mirror uninstalled or a new epoch began before the rebuild finished (#16199). */
	state: 'none' | 'running' | 'done' | 'cancelled';
	/** The seq the catch-up reflected (live ops start after it). */
	from_seq: number | null;
	decks: DeckId[];
}

let _rebuild: RebuildStatus = { state: 'none', from_seq: null, decks: [] };

/** B2BBOOTH-112: the last committed transport op placed on the audio clock. */
interface TransportPlacement {
	deck: DeckId;
	at_link_us: number;
	/** Context time (s) it took effect, null with no audio clock. */
	start_context_sec: number | null;
	/** ms past `at_link_us`; 0 on time; null with no audio clock. */
	late_ms: number | null;
}

let _lastTransport: TransportPlacement | null = null;

interface DeckLock {
	error_ms: number | null;
	action: string;
	trim: number;
	seek_in_flight: boolean;
	last_jog_perf_ms: number | null;
	resolve: string | null;
}

const _decks: Record<DeckId, DeckLock> = {
	1: _deckLock(),
	2: _deckLock(),
	3: _deckLock(),
	4: _deckLock()
};

function _deckLock(): DeckLock {
	return {
		error_ms: null,
		action: 'none',
		trim: 1,
		seek_in_flight: false,
		last_jog_perf_ms: null,
		resolve: null
	};
}

let _active: ActiveMirror | null = null;
let _lastApplyError: string | null = null;

export interface BoothMirrorSnapshot {
	installed: boolean;
	state: BoothState | null;
	role: BoothRole | null;
	/** The room output default the booth last applied (null: none while not live). */
	master_out_default: boolean | null;
	counters: MirrorCounters;
	rebuild: RebuildStatus;
	last_transport: TransportPlacement | null;
	last_apply_error: string | null;
	decks: Record<
		DeckId,
		{
			stale: boolean;
			display_ms: number | null;
			lock_error_ms: number | null;
			lock_action: string;
			lock_trim: number;
			resolve: string | null;
		}
	>;
}

/** Agent-readable status (window.musicDjToolsBoothMirror.status()). Allocates on read only. */
export function boothMirrorSnapshot(): BoothMirrorSnapshot {
	const now = _active?.deps.linkNowUs() ?? null;
	const decks = {} as BoothMirrorSnapshot['decks'];
	for (const deck of DECK_IDS) {
		const lock = _decks[deck];
		decks[deck] = {
			stale: _active === null || now === null || _active.display.isStale(deck, now),
			display_ms: _active === null || now === null ? null : _active.display.positionMs(deck, now),
			lock_error_ms: lock.error_ms,
			lock_action: lock.action,
			lock_trim: lock.trim,
			resolve: lock.resolve
		};
	}
	const snap = _active?.feed.snapshot() ?? null;
	return {
		installed: _active !== null,
		state: snap?.state ?? null,
		role: snap?.role ?? null,
		master_out_default: _active?.masterOutDefault ?? null,
		counters: { ..._counters },
		rebuild: { ..._rebuild, decks: [..._rebuild.decks] },
		last_transport: _lastTransport === null ? null : { ..._lastTransport },
		last_apply_error: _lastApplyError,
		decks
	};
}

// ---------------------------------------------------------------- install

interface ActiveMirror {
	feed: BoothMirrorFeed;
	deps: BoothMirrorDeps;
	display: ReturnType<typeof createBoothDisplay>;
	masterOutDefault: boolean | null;
}

/** `window.__odjBoothQuality` (BOOTH-QUALITY.md): the control laptop's drawn playhead, in frames. */
export interface BoothQualityHook {
	decks: DeckId[];
	shown(deck: DeckId): number | undefined;
	/** B2BBOOTH-106: every received control's hops on this laptop's Link clock (us): the partner
	 * page's input, its engine, this engine's receipt, this page's receipt and when the applied
	 * command resolved. The audible change is found in the output by the instruments. */
	controlHops(): BoothControlHop[];
}

export interface BoothControlHop {
	unit: string;
	ctl: string;
	value: number;
	cseq: number;
	page_us: number | null;
	engine_us: number | null;
	peer_us: number | null;
	received_us: number | null;
	applied_us: number | null;
}

/** Received-control hops kept under ?booth_quality=1 (one rig run is about 12 inputs). */
const CONTROL_HOPS_KEPT = 512;

export interface BoothMirrorHandle {
	uninstall(): void;
	/** Resolves when every committed op and control received so far has been applied. */
	idle(): Promise<void>;
	/** The control laptop's shown playhead (ms) at Link time `atLinkUs`, or null before samples. */
	displayPositionMs(deck: DeckId, atLinkUs: number): number | null;
}

function _isLive(snap: BoothFeedSnapshot): boolean {
	return (
		(snap.state === 'live' || snap.state === 'degraded') && snap.side !== null && snap.role !== null
	);
}

/** The unit a refusal of `op` is shown on (`booth` for deckless ops). */
function _opUnit(op: BoothOp): string {
	return 'deck' in op ? `deck:${op.deck}` : 'unit' in op ? op.unit : 'booth';
}

/** Proposals kept for attributing a later refusal (the joiner's arrive after the inviter answers). */
const REFUSAL_PIDS_KEPT = 64;
/** B2BBOOTH-123: a load of this page's counts as in flight (its grab may wait up to 1 s, its describe
 * hashes the file) for at most this long, so a lost answer never keeps the lease gate open. */
const BOOTH_LOAD_IN_FLIGHT_MS = 10_000;

/** This laptop's room output default for the booth (B2BBOOTH-32): on for the audio laptop and in
 * two outputs mode, off for the control laptop, null (leave it alone) while the booth is not live. */
export function boothMasterOutDefault(snap: BoothFeedSnapshot): boolean | null {
	if (!_isLive(snap)) return null;
	if (snap.two_outputs) return true;
	if (snap.role === 'audio') return true;
	if (snap.role === 'control') return false;
	if (snap.role === null) return null;
	const _exhaustive: never = snap.role;
	throw new Error(`booth mirror: unhandled role ${JSON.stringify(_exhaustive)}`);
}

/** #16199: thrown after an await when the application it belongs to is no longer live (the mirror
 * uninstalled, or an epoch ended); its queue counts it and never applies what came after. */
class BoothApplyCancelled extends Error {
	constructor() {
		super('booth mirror: application cancelled (uninstalled or a new epoch)');
	}
}

/** The decks a queued application of `op` is ordered on (B2BBOOTH-21, #16199): a deck op waits
 * only for its own deck's queue; an op that coordinates decks (`all`) is a barrier on all four. */
export function boothOpDecks(op: BoothOp): DeckId | 'all' {
	switch (op.op) {
		case 'load':
		case 'play':
		case 'pause':
		case 'cue':
		case 'seek':
		case 'hotcue':
		case 'loop':
		case 'loop_off':
		case 'ready':
			return op.deck;
		case 'grab':
		case 'yield':
		case 'refuse':
		case 'release':
		case 'locked':
			return _unitDeck(op.unit);
		case 'onair':
		case 'setting':
		case 'end':
			return 'all';
		default: {
			const _exhaustive: never = op;
			throw new Error(`booth mirror: unhandled op ${JSON.stringify(_exhaustive)}`);
		}
	}
}

function _unitDeck(unit: string): DeckId | 'all' {
	return unit.startsWith('deck:') ? (Number(unit.slice(5)) as DeckId) : 'all';
}

function _refusalKey(decision: Extract<BoothInputDecision, { kind: 'refuse' }>): string {
	return decision.unit ?? 'booth';
}

function _resetStatus(): void {
	for (const key of Object.keys(_counters) as (keyof MirrorCounters)[]) _counters[key] = 0;
	for (const deck of DECK_IDS) _decks[deck] = _deckLock();
	for (const key of Object.keys(boothMirrorRefusals)) delete boothMirrorRefusals[key];
	_lastApplyError = null;
	_lastTransport = null;
	_rebuild = { state: 'none', from_seq: null, decks: [] };
}

export function installBoothMirror(
	feed: BoothMirrorFeed,
	deps: BoothMirrorDeps
): BoothMirrorHandle {
	if (_active !== null) throw new Error('booth mirror is already installed');
	_resetStatus();
	const display = createBoothDisplay();
	const applier = createControlApplier();
	const proposedUnits = new Map<number, string>();
	/** B2BBOOTH-124: each deck's latest committed load seq this epoch (what a ready report names). */
	const loadSeqs = new Map<DeckId, number>();
	/** B2BBOOTH-124: the role this page last reported every deck's readiness for (a role edge to audio reports again). */
	let readyRole: string | null = null;
	/** B2BBOOTH-123: decks with a load of this page's not yet resolved in the log, and when it started. */
	const loadsInFlight = new Map<DeckId, number>();
	const loadInFlight = (deck: DeckId): boolean => {
		const since = loadsInFlight.get(deck);
		return since !== undefined && deps.nowPerfMs() - since < BOOTH_LOAD_IN_FLIGHT_MS;
	};
	const active: ActiveMirror = { feed, deps, display, masterOutDefault: null };
	_active = active;
	let applyingRemote = false;
	/** B2BBOOTH-21 (#16199): one application queue per deck, so a load resolving on one deck never
	 * holds a transport op on another; an `all` job waits for every deck and every deck waits for it. */
	const tails: Record<DeckId, Promise<void>> = {
		1: Promise.resolve(),
		2: Promise.resolve(),
		3: Promise.resolve(),
		4: Promise.resolve()
	};
	/** #16199: bumped on uninstall and on every epoch reset; a job queued under an older one is dropped. */
	let generation = 0;
	let installed = true;
	const guard = (gen: number): void => {
		if (!installed || gen !== generation) throw new BoothApplyCancelled();
	};
	const scopeDecks = (scope: DeckId | 'all'): readonly DeckId[] =>
		scope === 'all' ? DECK_IDS : [scope];
	const settle = (error: unknown): void => {
		if (error instanceof BoothApplyCancelled) _counters.ops_cancelled += 1;
		else reportApply(error);
	};
	/** Queue `work` behind the decks `scope` names; it becomes their new tail. */
	const enqueue = (scope: DeckId | 'all', work: (gen: number) => Promise<void>): void => {
		const gen = generation;
		const decks = scopeDecks(scope);
		const job = Promise.all(decks.map((deck) => tails[deck]))
			.then(() => {
				guard(gen);
				return work(gen);
			})
			.catch(settle);
		for (const deck of decks) tails[deck] = job;
	};
	/** Hold an application that is already running on `scope`'s queues, so later jobs and idle() wait for it. */
	const track = (scope: DeckId | 'all', running: Promise<void>): void => {
		const done = running.catch(settle);
		for (const deck of scopeDecks(scope))
			tails[deck] = Promise.all([tails[deck], done]).then(() => undefined);
	};
	/** The highest committed seq applied (or reflected by the install's catch-up), this epoch. */
	let appliedSeq = 0;
	const qualityOn = boothQualityRequested(globalThis.location?.search ?? '');
	const hops: BoothControlHop[] | null = qualityOn ? [] : null;
	let sampler: Ticker | null = null;
	let tick = 0;
	const samples: Record<DeckId, BoothPositionSample> = {
		1: { deck: 1, pos_frames: 0, at_link_us: 0, rate: 0 },
		2: { deck: 2, pos_frames: 0, at_link_us: 0, rate: 0 },
		3: { deck: 3, pos_frames: 0, at_link_us: 0, rate: 0 },
		4: { deck: 4, pos_frames: 0, at_link_us: 0, rate: 0 }
	};

	const view = (): BoothInputView => {
		const snap = feed.snapshot();
		return {
			live: _isLive(snap),
			side: snap.side,
			nowLinkUs: deps.linkNowUs(),
			transportLeadUs: (deck) =>
				((deps.seekLandingDelayMs(deck) ?? 0) +
					BOOTH_LATE_APPLY_LEAD_MS +
					BOOTH_TRANSPORT_MARGIN_MS) *
				1000,
			unit: (u) => feed.unit(u),
			loadInFlight,
			deckPositionMs: (deck) => deckAudioClockPositionMs(deck),
			hotCueMs: (deck, slot) =>
				deckStates[deck].hot_cues.find((cue) => cue.slot === slot)?.in_ms ?? null
		};
	};

	/** B2BBOOTH-124: on the AUDIO laptop, tell the engine deck `deck` has its current load loaded here (or
	 * nothing: seq 0) and where it sits. The engine releases what waited on it; a stale report is harmless. */
	const reportReady = async (deck: DeckId): Promise<void> => {
		const snap = feed.snapshot();
		if (!_isLive(snap) || snap.role !== 'audio') return;
		const seq = loadSeqs.get(deck) ?? 0;
		const posFrames = seq === 0 ? 0 : boothMsToFrames(deckAudioClockPositionMs(deck));
		_counters.ready_sent += 1;
		const result = await feed.propose({ op: 'ready', deck, seq, pos_frames: posFrames });
		if (result.refused !== null) {
			_counters.ready_refused += 1;
			if (result.refused !== 'stale_ready') engineRefused(`deck:${deck}`, result.refused, 'ready');
		}
	};

	const refuse = (decision: Extract<BoothInputDecision, { kind: 'refuse' }>): void => {
		boothMirrorRefusals[_refusalKey(decision)] = {
			source: 'local',
			reason: decision.reason,
			detail: decision.detail,
			grab: decision.grab,
			at_perf_ms: deps.nowPerfMs()
		};
	};

	const engineRefused = (unit: string, reason: string, what: string): void => {
		_counters.engine_refusals += 1;
		boothMirrorRefusals[unit] = {
			source: 'engine',
			reason,
			detail: `the booth engine refused ${what}: ${reason}`,
			grab: null,
			at_perf_ms: deps.nowPerfMs()
		};
	};

	/** Propose and show the engine's refusal on the op's unit (now, or when the inviter answers). */
	const propose = async (op: BoothOp): Promise<void> => {
		_counters.proposed += 1;
		const result = await feed.propose(op);
		const unit = _opUnit(op);
		if (result.refused !== null) engineRefused(unit, result.refused, op.op);
		else if (result.pid !== null) {
			proposedUnits.set(result.pid, `${unit}|${op.op}`);
			if (proposedUnits.size > REFUSAL_PIDS_KEPT)
				proposedUnits.delete(proposedUnits.keys().next().value as number);
		}
	};

	const onRefusal = (reason: string, pid: number | null): void => {
		const kept = pid === null ? undefined : proposedUnits.get(pid);
		if (kept === undefined) {
			engineRefused('booth', reason, pid === null ? 'a control' : `proposal ${pid}`);
			return;
		}
		const [unit, op] = kept.split('|');
		engineRefused(unit, reason, op);
	};

	const send = (decision: Extract<BoothInputDecision, { kind: 'control' }>): void => {
		feed.sendControl({ unit: decision.unit, ctl: decision.ctl, value: decision.value });
		_counters.controls_sent += 1;
	};

	// ------------------------------------------------ local input
	/** B2BBOOTH-16134e: the newest touch per unit, waiting for this side's grab to land. */
	const touchesWaitingForGrab = new Map<BoothUnit, Parameters<typeof decideBoothInput>[1]>();
	const replayGrantedTouches = (): void => {
		const side = feed.snapshot().side;
		for (const [unit, command] of touchesWaitingForGrab) {
			const holder = feed.unit(unit).holder;
			if (holder === null) continue;
			touchesWaitingForGrab.delete(unit);
			if (holder !== side) continue; // the partner took it first: the touch is dropped, as on a held unit
			void runPerformanceCommandFromUi(command).then((result) => {
				if (!result.ok && result.reason === 'failed') reportApply(result.error);
			});
		}
	};
	const route = (command: Parameters<typeof decideBoothInput>[1]): PerformanceBoothVerdict => {
		const v = view();
		const decision = decideBoothInput(v, command);
		switch (decision.kind) {
			case 'local':
				return { kind: 'run' };
			case 'drop':
				return { kind: 'consumed' };
			case 'refuse':
				// B2BBOOTH-16134e (the maintainer: "as if they're sharing one controller"): a unit nobody holds is
				// taken by touching it. The touch asks for the grab and replays once this side holds it.
				if (decision.reason === 'not_held' && decision.grab !== null) {
					touchesWaitingForGrab.set(decision.grab, command);
					propose({ op: 'grab', unit: decision.grab, phase: 'ask', reason: 'unheld' }).catch(
						reportApply
					);
					return { kind: 'consumed' };
				}
				refuse(decision);
				return { kind: 'refused', reason: decision.detail };
			case 'propose': {
				// B2BBOOTH-123: an op on a deck whose load is in flight goes after that load's proposal, in order.
				const op = decision.op;
				if (loadInFlight(op.deck)) enqueue(op.deck, () => propose(op).catch(reportApply));
				else propose(op).catch(reportApply);
				return { kind: 'consumed' };
			}
			case 'propose_load': {
				const { deck, stable_id } = decision;
				loadsInFlight.set(deck, deps.nowPerfMs());
				enqueue(deck, async () => {
					let track: BoothTrack;
					try {
						track = await deps.describeTrack(stable_id);
					} catch (error) {
						const detail = `load ${stable_id} on deck ${deck}: ${String(error)}`;
						boothMirrorRefusals[`deck:${deck}`] = {
							source: 'local',
							reason: 'describe_failed',
							detail,
							grab: null,
							at_perf_ms: deps.nowPerfMs()
						};
						loadsInFlight.delete(deck);
						console.error(`[booth-mirror] ${detail}`);
						return;
					}
					propose({ op: 'load', deck, track }).catch(reportApply);
				});
				return { kind: 'consumed' };
			}
			case 'control':
				send(decision);
				return { kind: 'run' };
			default: {
				const _exhaustive: never = decision;
				throw new Error(`booth mirror: unhandled decision ${JSON.stringify(_exhaustive)}`);
			}
		}
	};

	const bendTap = (deck: DeckId, offset: number): void => {
		if (applyingRemote) return;
		_decks[deck].last_jog_perf_ms = deps.nowPerfMs();
		const v = view();
		const decision = decideBoothBend(v, deck, offset);
		if (decision.kind === 'control') send(decision);
		else if (decision.kind === 'refuse') {
			if (offset === 1) return; // a spring-back to neutral is always local
			refuse(decision);
			throw new Error(decision.detail);
		}
	};

	// ------------------------------------------------ applying
	const reportApply = (error: unknown): void => {
		_counters.apply_errors += 1;
		_lastApplyError = error instanceof Error ? error.message : String(error);
		console.error('[booth-mirror] apply failed', error);
	};

	/** The tap runs synchronously inside setDeckTempoOffset's first turn, so the flag covers
	 * exactly this call: a received bend is applied, never sent back. */
	const applyRemoteBend = (deck: DeckId, offset: number): Promise<void> => {
		applyingRemote = true;
		try {
			return setDeckTempoOffset(deck, 'jog', offset);
		} finally {
			applyingRemote = false;
		}
	};

	/** This laptop's audio clock for placing a committed transport op on `deck`, or null with none. */
	const transportClock = (deck: DeckId): BoothTransportClock | null => {
		const stamp = deps.outputStamp();
		const now = deps.linkNowUs();
		const delayMs = deps.seekLandingDelayMs(deck);
		if (stamp === null || now === null || delayMs === null) return null;
		return {
			heardNowLinkUs: now + (stamp.performanceTime - deps.nowPerfMs()) * 1000,
			heardNowContextSec: stamp.contextTime,
			landingContextSec: stamp.contextTime + delayMs / 1000
		};
	};

	const noteTransport = (
		deck: DeckId,
		atLinkUs: number,
		startContextSec: number | null,
		lateMs: number | null
	): void => {
		_lastTransport = {
			deck,
			at_link_us: atLinkUs,
			start_context_sec: startContextSec,
			late_ms: lateMs === null ? null : Math.round(lateMs * 10) / 10
		};
		if (lateMs === null) _counters.transport_unknown += 1;
		else if (lateMs > 0) {
			_counters.transport_late += 1;
			_counters.transport_late_ms_max = Math.max(
				_counters.transport_late_ms_max,
				Math.round(lateMs * 10) / 10
			);
		} else _counters.transport_on_time += 1;
	};

	/** Apply one step of the application queued under `gen`; every await is followed by a `guard`
	 * before the next mutation, so a stopped mirror or an ended epoch applies nothing more (#16199). */
	const runStep = async (step: BoothApplyStep, gen: number): Promise<void> => {
		guard(gen);
		switch (step.kind) {
			case 'command':
				await dispatchBoothAppliedCommand(step.command);
				return;
			case 'bend':
				_decks[step.deck].last_jog_perf_ms = deps.nowPerfMs();
				await applyRemoteBend(step.deck, step.offset);
				return;
			case 'resolve_load': {
				const lock = _decks[step.deck];
				lock.resolve = 'resolving';
				try {
					const stableId = await deps.resolveLoad(step.track);
					lock.resolve = null;
					guard(gen);
					await dispatchBoothAppliedCommand({ type: 'load', deck: step.deck, stable_id: stableId });
				} catch (error) {
					lock.resolve =
						error instanceof BoothApplyCancelled
							? null
							: String(error instanceof Error ? error.message : error);
					throw error;
				}
				return;
			}
			case 'timed_play': {
				const clock = transportClock(step.deck);
				if (clock === null) {
					// No audio clock to place it on: the committed position, now, counted unknown.
					noteTransport(step.deck, step.at_link_us, null, null);
					if (
						Math.abs(deckAudioClockPositionMs(step.deck) - step.pos_ms) >
						BOOTH_PLAY_POS_TOLERANCE_MS
					) {
						await deps.lockSeek(step.deck, step.pos_ms);
						guard(gen);
					}
					await dispatchBoothAppliedCommand({ type: 'play', deck: step.deck, playing: true });
					return;
				}
				const planned = planTimedPlay(
					step,
					clock,
					deps.tempoAt(step.deck, clock.heardNowContextSec),
					deckAudioClockPositionMs(step.deck)
				);
				const play = planned.steps[planned.steps.length - 1];
				noteTransport(
					step.deck,
					step.at_link_us,
					play.kind === 'command' && play.command.type === 'play'
						? (play.command.start_at_context_sec ?? null)
						: null,
					planned.lateMs
				);
				for (const s of planned.steps) await runStep(s, gen);
				return;
			}
			case 'at': {
				const clock = transportClock(step.deck);
				if (clock === null) {
					noteTransport(step.deck, step.at_link_us, null, null);
				} else {
					const timing = planTransportTiming(step.at_link_us, 0, 0, clock);
					noteTransport(step.deck, step.at_link_us, timing.startContextSec, timing.lateMs);
					// Issued now it lands at the schedule time; wait until that lands on the instant.
					const waitMs =
						timing.lateMs > 0 ? 0 : (timing.startContextSec - clock.landingContextSec) * 1000;
					if (waitMs > 0) await new Promise<void>((resolve) => setTimeout(resolve, waitMs));
				}
				await runStep(step.step, gen);
				return;
			}
			case 'lock_seek':
				await deps.lockSeek(step.deck, step.ms);
				return;
			case 'unsupported':
				_counters.unsupported += 1;
				console.warn(`[booth-mirror] ${step.detail}`);
				return;
			default: {
				const _exhaustive: never = step;
				throw new Error(`booth mirror: unhandled step ${JSON.stringify(_exhaustive)}`);
			}
		}
	};

	/** Per-epoch state starts again: the engine's cseq restarts at 1 in a new epoch. */
	const resetEpoch = (): void => {
		generation += 1; // #16199: what the ended epoch still had queued is never applied
		applier.reset();
		display.reset();
		proposedUnits.clear();
		loadSeqs.clear();
		readyRole = null; // B2BBOOTH-124: a new epoch's engine has heard no ready report from this page yet
	};

	/** A new epoch: its seq starts again at 1 too. (`end` does not reset it: an `end` is the
	 * last op of its epoch, and a replay of that epoch's ops must still be dropped.) */
	const newEpoch = (): void => {
		resetEpoch();
		appliedSeq = 0;
		partnerLog.length = 0;
		publishPartnerDecks(noPartnerDecks());
	};

	// B2BBOOTH-16134b: the load and end ops decide which decks hold the other DJ's track.
	// The other DJ's name: the pairing's own peer label (this laptop's engine says it at once),
	// else the PEER answer's DJ name; "the other DJ" only until either is known.
	const partnerLog: { by: BoothSide; op: BoothOp }[] = [];
	let pairedLabel: string | null = null;
	const publishPartners = (): void => {
		const name = pairedLabel ?? peerDjName() ?? 'the other DJ';
		publishPartnerDecks(partnerDecksFromLog(partnerLog, feed.snapshot().side, name));
	};
	const notePartnerOp = (by: BoothSide, op: BoothOp): void => {
		if (op.op !== 'load' && op.op !== 'end') return;
		partnerLog.push({ by, op });
		publishPartners();
	};
	getPairing()
		.then((pairing) => {
			pairedLabel = pairing.peer_label ?? null;
			publishPartners();
		})
		.catch((error: unknown) =>
			console.error('[booth-mirror] could not read the partner name from the pairing', error)
		);

	const onCommitted = (op: BoothOp, seq: number, by: BoothSide): void => {
		// The catch-up (or an earlier delivery) already holds every op at or below appliedSeq.
		if (seq <= appliedSeq) {
			_counters.ops_already_applied += 1;
			return;
		}
		appliedSeq = seq;
		notePartnerOp(by, op);
		if (op.op === 'end') resetEpoch();
		if (op.op === 'load') loadSeqs.set(op.deck, seq);
		// B2BBOOTH-123: the log resolved a load in flight here: it committed, or its grab ended.
		if (op.op === 'load') loadsInFlight.delete(op.deck);
		else if ((op.op === 'refuse' || op.op === 'locked') && op.unit.startsWith('deck:'))
			loadsInFlight.delete(Number(op.unit.slice(5)) as DeckId);
		enqueue(boothOpDecks(op), async (gen) => {
			try {
				for (const step of planCommittedOp(op)) await runStep(step, gen);
				_counters.ops_applied += 1;
			} catch (error) {
				settle(error);
				return;
			}
			// B2BBOOTH-124: the load is loaded here; the audio laptop says so, and a held play goes out.
			if (op.op === 'load' && loadSeqs.get(op.deck) === seq) {
				guard(gen);
				await reportReady(op.deck).catch(reportApply);
			}
		});
	};

	const onControl = (control: BoothControl, trace?: BoothTrace): void => {
		const hop: BoothControlHop | null =
			hops === null
				? null
				: {
						unit: control.unit,
						ctl: control.ctl,
						value: control.value,
						cseq: control.cseq,
						page_us: trace?.page_us ?? null,
						engine_us: trace?.engine_us ?? null,
						peer_us: trace?.peer_us ?? null,
						received_us: deps.linkNowUs(),
						applied_us: null
					};
		if (hop !== null && hops !== null) {
			hops.push(hop);
			if (hops.length > CONTROL_HOPS_KEPT) hops.shift();
		}
		if (!applier.accept(control)) {
			_counters.controls_dropped += 1;
			return;
		}
		let step: BoothApplyStep;
		try {
			step = planControl(control);
		} catch (error) {
			reportApply(error);
			return;
		}
		_counters.controls_applied += 1;
		// Continuous controls skip the op queues: latest wins, never queued behind a load.
		const applied = runStep(step, generation).then(() => {
			if (hop !== null) hop.applied_us = deps.linkNowUs();
		});
		track(_unitDeck(control.unit), applied);
	};

	// ------------------------------------------------ position lock (control laptop)
	/** Where a re-lock seek issued NOW must land: the audio laptop's position at the instant the
	 * seek will be HEARD here (the engine's schedule time, output latency included). A fixed lead
	 * under-shot it by the transport lead plus the output latency: on the full pair rig every seek
	 * landed 60 ms behind and re-seeked forever (214 seeks in 75 s, Thu 15 Oct 2026). */
	const seekTargetMs = (deck: DeckId): number => {
		const stamp = deps.outputStamp();
		const now = deps.linkNowUs();
		const delayMs = deps.seekLandingDelayMs(deck);
		if (stamp === null || now === null || delayMs === null)
			throw new Error(`booth lock: deck ${deck} has no audio clock to place a seek`);
		const heardNowLinkUs = now + (stamp.performanceTime - deps.nowPerfMs()) * 1000;
		const target = display.positionMs(deck, heardNowLinkUs + delayMs * 1000);
		if (target === null)
			throw new Error(`booth lock: deck ${deck} lost its position samples before the seek`);
		return target;
	};

	const lockDeck = (deck: DeckId): void => {
		const lock = _decks[deck];
		if (lock.seek_in_flight || deckStates[deck].stable_id === null || !deckStates[deck].playing)
			return;
		const stamp = deps.outputStamp();
		const now = deps.linkNowUs();
		if (stamp === null || now === null) {
			_counters.lock_unknown += 1;
			return;
		}
		const tLink = now + (stamp.performanceTime - deps.nowPerfMs()) * 1000;
		const remote = display.positionMs(deck, tLink);
		const rate = display.rate(deck);
		if (remote === null || rate === null || rate === 0) return;
		const local = deps.enginePosition(deck, stamp.contextTime).ms;
		const errorMs = positionLockErrorMs(local, remote);
		const msSinceJog =
			lock.last_jog_perf_ms === null ? null : deps.nowPerfMs() - lock.last_jog_perf_ms;
		const action = decidePositionLock({ errorMs, msSinceJog });
		lock.error_ms = errorMs;
		lock.action = action.kind;
		if (action.kind === 'trim' || action.kind === 'none') {
			const offset = action.kind === 'trim' ? action.offset : 1;
			if (offset === lock.trim) return;
			lock.trim = offset;
			if (action.kind === 'trim') _counters.lock_trims += 1;
			deps.setLockTrim(deck, offset).catch(reportApply);
		} else if (action.kind === 'seek') {
			lock.seek_in_flight = true;
			lock.last_jog_perf_ms = null;
			lock.trim = 1;
			_counters.lock_seeks += 1;
			deps
				.setLockTrim(deck, 1)
				.then(() => deps.lockSeek(deck, seekTargetMs(deck)))
				.catch(reportApply)
				.finally(() => {
					lock.seek_in_flight = false;
				});
		} else if (action.kind === 'hold') {
			// a jog is in progress; correcting now would fight the hand
		}
	};

	const onPosition = (sample: BoothFeedPosition): void => {
		if (sample.clock === 'unknown') {
			_counters.positions_clock_unknown += 1;
			return;
		}
		const now = deps.linkNowUs();
		if (now === null) {
			_counters.lock_unknown += 1;
			return;
		}
		if (!display.ingest(sample, now)) return;
		if (feed.snapshot().role === 'control') lockDeck(sample.deck);
	};

	// ------------------------------------------------ sampler (audio laptop)
	const sampleTick = (): void => {
		tick += 1;
		const stamp = deps.outputStamp();
		const now = deps.linkNowUs();
		if (stamp === null || now === null) {
			_counters.samples_unknown += 1;
			return;
		}
		const atLinkUs = Math.round(now + (stamp.performanceTime - deps.nowPerfMs()) * 1000);
		for (const deck of DECK_IDS) {
			const st = deckStates[deck];
			if (st.stable_id === null) continue;
			if (!st.playing && tick % BOOTH_PAUSED_SAMPLE_EVERY !== 1) continue;
			const position = deps.enginePosition(deck, stamp.contextTime);
			const sample = samples[deck];
			sample.pos_frames = boothMsToFrames(position.ms);
			sample.at_link_us = atLinkUs;
			sample.rate = st.playing ? position.rate : 0;
			feed.sendPosition(sample);
			_counters.samples_sent += 1;
		}
	};

	// ------------------------------------------------ roles
	const applyRole = (): void => {
		const snap = feed.snapshot();
		const live = _isLive(snap);
		// Edge-triggered: the default lands once per role change; a DJ who raises it keeps it.
		const masterOut = boothMasterOutDefault(snap);
		if (masterOut !== active.masterOutDefault) {
			active.masterOutDefault = masterOut;
			if (masterOut !== null) track('all', deps.setMasterOut(masterOut));
		}
		// B2BBOOTH-124: taking the audio role (install or a switch), report every deck this page has as it is now,
		// after whatever is queued (a rebuild, a load): an empty deck at seq 0, a loaded one at its load.
		if (live && snap.role === 'audio' && readyRole !== 'audio') {
			readyRole = 'audio';
			enqueue('all', async (gen) => {
				for (const deck of DECK_IDS) {
					guard(gen);
					const loaded =
						(loadSeqs.get(deck) ?? 0) === 0 ||
						(deckStates[deck].stable_id !== null && _decks[deck].resolve === null);
					if (loaded) await reportReady(deck).catch(reportApply);
				}
			});
		} else if (!(live && snap.role === 'audio')) {
			readyRole = null;
		}
		const sample = live && snap.role === 'audio';
		if (sample && sampler === null) {
			tick = 0;
			sampler = deps.startTicker(BOOTH_SAMPLE_MS, sampleTick);
		} else if (!sample && sampler !== null) {
			sampler.stop();
			sampler = null;
		}
	};

	// ------------------------------------------------ catch-up (S2c: a page reload mid-booth)
	/** Rebuild the decks the catch-up holds a track for: resolve and load every deck first, then
	 * the controls (a deck's tempo needs its track), then each deck's loop, position and transport,
	 * planned at the moment it runs. Queued on all four decks, so every live op waits for it. */
	const rebuild = async (
		caught: BoothCatchUp,
		folds: Record<DeckId, BoothDeckFold>,
		anchors: Record<DeckId, BoothRebuildAnchor | null>,
		status: RebuildStatus,
		gen: number
	): Promise<void> => {
		try {
			await rebuildDecks(caught, folds, anchors, status, gen);
		} catch (error) {
			if (error instanceof BoothApplyCancelled) status.state = 'cancelled';
			throw error;
		}
		status.state = 'done';
	};

	const rebuildDecks = async (
		caught: BoothCatchUp,
		folds: Record<DeckId, BoothDeckFold>,
		anchors: Record<DeckId, BoothRebuildAnchor | null>,
		status: RebuildStatus,
		gen: number
	): Promise<void> => {
		const wasLoaded = new Map<DeckId, boolean>();
		for (const deck of status.decks) {
			const lock = _decks[deck];
			lock.resolve = 'resolving';
			try {
				const stableId = await deps.resolveLoad(folds[deck].track as BoothTrack);
				lock.resolve = null;
				guard(gen);
				const commands = planDeckLoad(deck, stableId, deckStates[deck].stable_id);
				for (const command of commands) {
					await dispatchBoothAppliedCommand(command);
					guard(gen);
				}
				wasLoaded.set(deck, commands.length === 0);
			} catch (error) {
				if (error instanceof BoothApplyCancelled) {
					lock.resolve = null;
					throw error;
				}
				lock.resolve ??= String(error instanceof Error ? error.message : error);
				reportApply(error);
			}
		}
		for (const control of caught.controls) {
			// A bend or jog is a gesture in flight, not a setting: never replayed.
			if (control.ctl === 'pitch_bend' || control.ctl === 'jog') continue;
			// A partner value superseded by a live one received during the rebuild stays superseded.
			if (control.side !== caught.side && !applier.isNewest(control)) continue;
			try {
				await runStep(planControl(control), gen);
				_counters.rebuild_controls += 1;
			} catch (error) {
				if (error instanceof BoothApplyCancelled) throw error;
				reportApply(error);
			}
		}
		for (const [deck, loaded] of wasLoaded) {
			const now = deps.linkNowUs();
			if (now === null) {
				reportApply(
					new Error(`booth rebuild: no Link clock, deck ${deck} left at its load position`)
				);
				continue;
			}
			const commands = planDeckPosition(
				deck,
				folds[deck],
				anchors[deck],
				{
					wasLoaded: loaded,
					positionMs: deckAudioClockPositionMs(deck),
					playing: deckStates[deck].playing
				},
				now + BOOTH_LOCK_SEEK_LATENCY_MS * 1000
			);
			try {
				for (const command of commands) {
					guard(gen);
					await dispatchBoothAppliedCommand(command);
				}
				_counters.rebuild_decks += 1;
			} catch (error) {
				if (error instanceof BoothApplyCancelled) throw error;
				reportApply(error);
			}
		}
	};

	/** Read the catch-up and queue its rebuild. Called in the same task as the listeners are added
	 * below, so an event is either in the catch-up or delivered after it, never both, never lost. */
	const catchUp = (): void => {
		const caught = feed.catchUp();
		appliedSeq = caught.seq;
		for (const committed of caught.ops) notePartnerOp(committed.by, committed.op);
		for (const committed of caught.ops)
			if (committed.op.op === 'load') loadSeqs.set(committed.op.deck, committed.seq);
		const now = deps.linkNowUs();
		for (const control of caught.controls)
			if (control.side !== caught.side) applier.accept(control);
		if (now !== null)
			for (const position of caught.positions)
				if (position.clock !== 'unknown') display.ingest(position, now);
		const folds = foldBoothDecks(caught.ops);
		const decks = decksToRebuild(folds);
		const work = decks.length > 0 || caught.controls.length > 0;
		_rebuild = { state: work ? 'running' : 'none', from_seq: caught.seq, decks };
		if (!work || !_isLive(feed.snapshot())) return;
		const anchors = {} as Record<DeckId, BoothRebuildAnchor | null>;
		for (const deck of decks)
			anchors[deck] = rebuildAnchor(
				folds[deck],
				caught.positions.find((p) => p.deck === deck),
				deckTempo(caught.controls, deck)
			);
		const status = _rebuild;
		enqueue('all', (gen) => rebuild(caught, folds, anchors, status, gen));
	};

	const unsubscribe = [
		installPerformanceBoothGate({ route }),
		installBoothBendTap(bendTap),
		feed.onCommitted(onCommitted),
		feed.onControl(onControl),
		feed.onPosition(onPosition),
		feed.onEpoch(newEpoch),
		feed.onRefusal(onRefusal),
		feed.onStateChange(applyRole),
		feed.onStateChange(replayGrantedTouches)
	];
	const host = globalThis as {
		musicDjToolsBoothMirror?: { status: () => BoothMirrorSnapshot };
		__odjBoothQuality?: BoothQualityHook;
	};
	host.musicDjToolsBoothMirror = { status: boothMirrorSnapshot };
	// B2BBOOTH-33: what the S4 tap samples once per animation frame; never defined without the param.
	const quality: BoothQualityHook | null = qualityOn
		? {
				decks: [...DECK_IDS],
				shown: (deck) => {
					const now = deps.linkNowUs();
					return now === null ? undefined : (display.positionFrames(deck, now) ?? undefined);
				},
				controlHops: () => (hops ?? []).map((h) => ({ ...h }))
			}
		: null;
	if (quality !== null) host.__odjBoothQuality = quality;
	try {
		catchUp();
		applyRole();
	} catch (error) {
		for (const off of unsubscribe) off();
		_active = null;
		throw error;
	}

	return {
		uninstall() {
			// #16199: what is still queued or awaiting (a resolve, a timed play) applies nothing more.
			installed = false;
			generation += 1;
			for (const off of unsubscribe) off();
			publishPartnerDecks(noPartnerDecks());
			sampler?.stop();
			sampler = null;
			// The room output stays where it is: un-muting a laptop the booth silenced would be the
			// unsafe direction (Speakers off is visible in the LINK panel and one click away).
			if (host.musicDjToolsBoothMirror?.status === boothMirrorSnapshot)
				delete host.musicDjToolsBoothMirror;
			if (quality !== null && host.__odjBoothQuality === quality) delete host.__odjBoothQuality;
			if (_active === active) _active = null;
		},
		async idle() {
			let seen: Promise<void>[];
			do {
				seen = DECK_IDS.map((deck) => tails[deck]);
				await Promise.all(seen);
			} while (DECK_IDS.some((deck, i) => tails[deck] !== seen[i]));
		},
		displayPositionMs: (deck, atLinkUs) => display.positionMs(deck, atLinkUs)
	};
}
