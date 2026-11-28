/**
 * B2B Link session, live half (LINK-12..LINK-16; contract private-path-redacted).
 *
 * While Link is joined (`setLinkTempo(true)` starts this, `false` stops it) the
 * page polls `GET /api/v1/link/clock` at 4 Hz. Each poll is also a clock ping:
 * the request is bracketed with `performance.now()` and the min-RTT of the last
 * LINK_PING_WINDOW (60 s) gives the page<->Link host time offset. With the engine's output timestamp
 * that places any AudioContext time on the session timeline.
 *
 * Roles (one session, peer-equal Link, DJ semantics on top):
 * - FOLLOWING (default): the master deck's base tempo is set to the session
 *   tempo, then its bar phase is held on the session's with bounded tempo
 *   trims, never a seek while playing. Works with any peer, including a
 *   commercial app that never forces the timeline: the session is followed as is.
 * - ON AIR: the session follows this laptop. Taking the role proposes the
 *   master deck tempo and forces the timeline ONCE so session bar boundaries
 *   land on the deck's bar 1; after that only tempo proposals, and the deck
 *   holds its phase on the session with the same (tiny) trims. If another peer
 *   forces the timeline (a phase jump this page did not cause), this laptop
 *   drops to FOLLOWING and says why.
 *
 * BEAT SYNC under Link (Sat 10 Oct 2026, "sync both to the click track"): every
 * other playing deck with BEAT SYNC on gets its OWN lock on the session, the
 * same tempo-bend hold as the master (base = session tempo, bounded trims, never
 * a seek, a whole-beat bar offset reported per deck and never walked). Followers
 * always follow the session, ON AIR included. The engine's master-chain Beat
 * Sync stands down meanwhile (`link-beat-sync-owner.ts`): no re-join seeks a running
 * follower, and the master's trims no longer drop follower locks.
 *
 * Quantized play: `armQuantizedPlay(deck)` starts a paused deck so its next
 * downbeat lands on the next session bar; AutoPlay awaits the same start through
 * `startOnLinkBar` (PLAY-29). Pure math: `link-session-math.ts`.
 *
 * Master change (LINK-102): when the master deck changes while this laptop may
 * move the session (ON AIR, or no peers), the session bar is re-anchored on the
 * new master's bar 1 ONCE, so the next bar start lands on the bar the PA hears.
 * The first master a session sees is adopted (a JOIN or a reload writes nothing);
 * FOLLOWING a peer writes nothing and the bar offset is reported (LINK-103).
 */
import {
	getLinkClock,
	pingLinkClock,
	postLinkRole,
	proposeLinkTempo,
	reportLinkTimelineJump,
	setLinkBeat,
	type LinkClock
} from '$lib/api';
import { API_BASE } from '$lib/api/base';
import { api, unwrap } from '$lib/api/rb-http';
import { ApiError } from '$lib/api/errors';
import {
	subscribe,
	subscribeResync,
	TOPIC_LINK_CHANGED,
	type Unsubscribe
} from '$lib/api/events-bus';
import { rustMode } from '$lib/audio-engine/rust-mode.svelte';
import { DECK_IDS, type DeckId } from '$lib/player/constants';
import { effectiveBeatSync } from '$lib/player/grid-features';
import { deckStates, pitchRanges } from '$lib/player/state.svelte';
import { gridBpmAt } from '$lib/rb/beat-sync-math';
import { LINK_PHRASE_BARS } from '$lib/rb/link/link-phrase-lines';
import {
	deckPhrasePosition,
	laneAnchorFromPeer,
	laneGridClaim,
	masterPhraseAnchorBeat,
	resolveLaneGrid,
	type LaneGrid,
	type LaneGridClaim,
	type LaneGridOwn,
	type LaneLead
} from '$lib/rb/link/link-master-grid';
import { pushToast } from '$lib/stores.svelte';
import { peerDecks } from './b2b-peer.svelte';
import { peerFreshness } from './b2b-peer';
import { peerDisplayName } from './b2b-shout';
import { setLinkBeatSyncOwner } from './link-beat-sync-owner';
import { tabWritesHeld } from './link-tab-writes';
import { chaseActive, chaseBend, registerChaseConsumer } from '../nudge-chase';
import {
	continuityStamp,
	noteLinkPhase,
	noteLinkTempo,
	startLinkContinuity,
	stopLinkContinuity
} from './link-continuity.svelte';

// JOGWHEEL-02: the Link hold chases a DJ nudge (fast clamped bend while nudged).
registerChaseConsumer('link');
import {
	LINK_FINE_NUDGE_MS,
	LINK_PING_WINDOW,
	LINK_QUANTUM,
	audioTimeToPerfMs,
	beatAtLinkUs,
	beatsToMs,
	decideLinkNudge,
	deckBarPhase,
	deckPhaseInSessionBeats,
	foldedPhaseErrorBeats,
	linkFollowRatio,
	linkTempoNormalization,
	detectTimelineJump,
	estimateClockOffset,
	linkUsToPerfMs,
	nextDownbeatSec,
	perfMsToAudioTime,
	perfMsToLinkUs,
	phaseOf,
	planQuantizedStart,
	splitBarError,
	type ClockOffset,
	type LinkTimeline,
	type PingSample,
	type QuantizedStart
} from './link-session-math';

import { linkSession, type LinkDeckView, type LinkRole } from './link-session-state.svelte';
import type { BoothWire } from './booth/booth-wire.svelte';
import { boothOffReason, boothUi } from './booth-ui-state.svelte';
import { LOCKED_MS } from './link-constants.generated';
import {
	ARM_CLOCK_STALE_MS,
	armBoundMs,
	armClockRefusal,
	armConfirmAtMs,
	armDeckStarted,
	armGridWaitMs,
	armPlayedNowText,
	type LinkArmOutcome
} from './link-arm-policy';

if (linkSession.quantum !== LINK_QUANTUM) {
	throw new Error(
		`link-session-state starts at quantum ${linkSession.quantum}, link-session-math says ${LINK_QUANTUM}`
	);
}

export {
	linkSession,
	type LinkDeckView,
	type LinkLockState,
	type LinkRole,
	type LinkSessionView
} from './link-session-state.svelte';

/** What the page wires in: the engine half (Web Audio) and the tempo dispatcher. */
export interface LinkSessionEngine {
	/** LINKCTX-01: the audio clock, or null before the page has an audio graph (audio starts
	 * lazily on first play, AUTOSTART), so joining Link first is a normal ordering, not a fault. */
	contextNow(): number | null;
	/** The output timestamp, or null without a context; `_outputStamp` also rejects a warming one. */
	outputTimestamp(): { contextTime?: number; performanceTime?: number } | null;
	positionSec(deck: DeckId, contextTime: number): number;
	/** The phase hold's trim: the deck PLAYS at `ratio` through its temporary `link` offset;
	 * its base, BPM readout and zoom do not move (TEMPO-OFFSET-01). */
	trimTempo(deck: DeckId, ratio: number): Promise<unknown>;
	/** The Link BASE for a deck the tempo command cannot reach (a BEAT SYNC follower). */
	setBaseTempo(deck: DeckId, ratio: number): Promise<unknown>;
	/** The hold let go of `deck`: its `link` offset goes back to none. */
	releaseTrim(deck: DeckId): Promise<unknown>;
	transportLeadSec(deck: DeckId): number;
	play(deck: DeckId, atContextSec: number): Promise<unknown>;
	pause(deck: DeckId): Promise<unknown>;
	/** LINK-114: a phase-keeping jump of whole deck beats (the engine's beat jump), so a BAR-mode
	 * deck already on the beat moves onto the bar without losing the beat. */
	beatJump(deck: DeckId, beats: number): Promise<unknown>;
	/** LINK-115 / GRIDFALL: ask for `deck`'s beat grid (generated or a fallback) when an armed play finds none. */
	requestBeatGrid(deck: DeckId): void;
}
type TempoDispatch = (command: { type: 'tempo'; deck: DeckId; ratio: number }) => Promise<unknown>;
/** P2-11: what a Link bar start sends, through its caller's dispatcher (AutoPlay: the
 * performance-command queue with the autoplay-handoff origin). */
export type LinkStartCommand =
	| { type: 'tempo'; deck: DeckId; ratio: number }
	| { type: 'play'; deck: DeckId; playing: true; start_at_context_sec: number };
export type LinkStartDispatch = (command: LinkStartCommand) => Promise<unknown>;

const POLL_MS = 250;
/** Pings fired back to back on start, so the first lock has an offset to use. */
const WARMUP_PINGS = 8;
/** A phase jump inside this long after our own force is ours, not a takeover. */
const SELF_FORCE_GRACE_MS = 2000;
// |error| at or under LOCKED_MS reads as locked; above the fine-nudge line, locking (LINKCONST-01: generated).
/** Base tempo ratios closer than this are the same (Link rounds tempo ~1e-6). */
const BASE_EQUAL_RTOL = 1e-4;
/** A trim is resent only when it moved by more than this ratio. */
const TRIM_RESEND = 0.0003;
/** Quantized start: at least this much warning beyond the transport lead. */
const ARM_LEAD_US = 150_000;
/** Look this far ahead when measuring, so the projected position is schedulable. */
const MEASURE_AHEAD_S = 0.05;
/** LINKCTX-01: why the audio-clock readings are missing while Link is joined. */
export const NO_AUDIO_GRAPH_REASON =
	'the page has no audio graph yet (audio starts on the first play), so there is no audio clock to read';

/** LINKCTX-01: the audio clock now, or throw naming `what` and the reason (for paths that need it). */
function _audioNowOrThrow(engine: LinkSessionEngine, what: string): number {
	const now = engine.contextNow();
	if (now === null) throw new Error(`${what}: ${NO_AUDIO_GRAPH_REASON}`);
	return now;
}

/** LINKCTX-01: null while the audio clock can be read, else why not (the view says it). */
export function linkAudioClockReason(): string | null {
	if (_engine === null) return 'no audio engine is installed on this page';
	return _engine.contextNow() === null ? NO_AUDIO_GRAPH_REASON : null;
}
/** A poll waits at most this long for the decks' holds, then moves on: a deck whose
 * schedule is slow keeps its hold in flight and is skipped until it returns, so it can
 * never stop the master's or another deck's hold (rehearsal round 1, Sat 10 Oct 2026). */
const HOLD_WAIT_MS = 400;
/** A hold in flight longer than this is reported in `lastError`, naming deck and stage. */
const HOLD_STALL_REPORT_MS = 2000;
/** Holds keep running on the last session timeline while a clock read is slow: the
 * timeline is a line that only moves when a peer moves tempo or forces the beat, and
 * the clock offset rests on pings that stay valid for a minute. Rehearsal round 2,
 * Sat 10 Oct 2026: under load a clock read waited up to 69 s QUEUED IN THE BROWSER
 * (HTTP/1.1 connections to the host all busy) while the server answered in 0.5 s.
 * Pausing the holds then would leave every deck free-running on its last trim, which
 * is never better than the last timeline, so they never pause; past this the message
 * says the clock has not answered (a peer's tempo change would not be seen yet). */
let _clockSilentMs = 30_000;
/** Past this a slow clock read is reported while the holds carry on. */
const LINK_CLOCK_SLOW_REPORT_MS = 2000;

let _engine: LinkSessionEngine | null = null;
let _dispatchTempo: TempoDispatch | null = null;
let _timer: ReturnType<typeof setInterval> | null = null;
/** The shared booth wiring (B2BBOOTH-38), loaded only when this laptop's engine has the booth on. */
let _boothWire: BoothWire | null = null;
let _polling = false;
/** LINK-118: a `link.changed` (or a bus resync) arrived while a clock read was in flight: read
 * again once it returns, exactly once however many arrived, and never beside it. */
let _pollAgain = false;
let _pollTimerPausedForTests = false;
let _unsubscribeLinkPush: Unsubscribe[] = [];
/** Holds run from the poll, and from their own timer while a clock read is slow. */
let _holdTimer: ReturnType<typeof setInterval> | null = null;
let _holding = false;
let _lastHoldTickMs = -Infinity;
/** Page time of the last clock read that gave a usable timeline, or null since none did. */
let _clockOkAtMs: number | null = null;
let _pings: PingSample[] = [];
let _offset: ClockOffset | null = null;
let _timeline: LinkTimeline | null = null;
let _timelineAtUs: number | null = null;
let _selfForceAtMs = -Infinity;
/** Per held deck (master and BEAT SYNC followers): the tempo the session asked for, and the last ratio we scheduled. */
/** One deck's hold: `base` the tempo it holds the phase around, `sent` the deck BASE
 * (`st.pitch`) as of our own last base write (another value is another writer's), `trim`
 * the rate last trimmed to (null: not known, so the next decision is sent). */
interface _LinkLock {
	base: number;
	sent: number;
	trim: number | null;
}
const _locks = new Map<DeckId, _LinkLock>();

/** Retire `deck`'s hold and drop its trim: a trim never outlives its hold (TEMPO-OFFSET-01). */
function _retireLock(deck: DeckId): void {
	_locks.delete(deck);
	if (_engine === null) return;
	void _engine.releaseTrim(deck).catch((error: unknown) => {
		_reportLinkFault(
			`deck ${deck}: dropping the Link trim failed: ${_message(error)}`,
			'release-trim'
		);
	});
}
/** LINK-114: per deck, the track (stable id) a BAR-mode deck was already placed on the bar for
 * since it last started playing. One placement per play: a DJ's own beat jump after it is kept
 * (reported as the bar offset), exactly as Beat Sync's BAR mode aligns on join only. */
const _barPlaced = new Map<DeckId, string | null>();
/** LINK-114: the last placement decision (whether it jumped), for agents (`hold.last_bar_placement`). */
let _lastBarPlacement: {
	deck: DeckId;
	bar_offset_beats: number;
	jumped: boolean;
	at_ms: number;
} | null = null;
/** LINK-114: the master re-anchor (POST /link/beat) still in flight, and since when (page ms). */
let _reanchorFlight: { promise: Promise<void>; startedAtMs: number } | null = null;
/** NUDGE-09: per held deck, the phase offset the DJ dragged in against the session (ms,
 * positive = ahead), held by the lock instead of corrected. Kept apart from `_locks`,
 * which is rebuilt on every re-base, and keyed by the track so a new load starts at 0. */
const _heldOffsets = new Map<DeckId, { stableId: string | null; ms: number }>();
/** Per deck, the hold that is still running: the await it is in and since when (page ms). */
type HoldStage = 'measure' | 'base' | 'lead' | 'trim' | 'bar';
const _inFlight = new Map<DeckId, { stage: HoldStage; startedAtMs: number }>();
/** Per deck, the longest a hold has been in flight this session (ms), for diagnostics. */
const _maxHoldMs = new Map<DeckId, number>();
/** Per deck, page time the last hold on it started: a gap here is a deck nobody held. */
const _lastHoldStartMs = new Map<DeckId, number>();
/** Hold failures not reported yet: a hold that fails after its poll stopped waiting is
 * reported by the next poll, never dropped. */
let _holdErrors: string[] = [];
/** Bumped by every stop, so a hold still in flight from an older session writes nothing. */
let _sessionEpoch = 0;
let _armedTimer: ReturnType<typeof setTimeout> | null = null;
/** LINK-102: the master deck (and its track) the session bar was last anchored on or adopted,
 * null until this session has seen one. Kept across a gap with no master, so a paused and
 * resumed master is not a change. */
let _anchoredMaster: { deck: DeckId; stableId: string | null } | null = null;
/** LINK-100: a reloaded page adopts the master it finds, even with no peers (it writes nothing). */
let _adoptFirstMaster = false;
let _previousSessionBpm: number | null = null;
/** Bumped by every role change this page makes, so a clock read that started
 * before it (and so carries the old role) is not taken as the CLI changing it back. */
let _roleEpoch = 0;
let _proposal: { bpm: number; polls: number } | null = null;
/** Tempos closer than this are the same tempo (shared with link-tempo.ts). */
const LINK_TEMPO_TOLERANCE_BPM = 0.02;
const PROPOSAL_SETTLE_POLLS = 8;
/** LINKROLE-01: the engine owns the role, its take-over number and the clash rule
 * (apps/b2b_sync/link_roles.py); this page renders what the clock poll reports. */
let _tookSeq: number | null = null;
/** This engine's id from the clock answer: the key both laptops compare on a lane-grid tie. */
let _engineId: string | null = null;
/** LINKLANE-01: whose grid the lane draws, as the engine names it; null before the first answer. */
let _laneLead: LaneLead | null = null;

export function installLinkSession(
	engine: LinkSessionEngine | null,
	dispatchTempo: TempoDispatch | null
): void {
	_engine = engine;
	_dispatchTempo = dispatchTempo;
}

/** True while the session drives the master deck's tempo (link-tempo's own poll stands down). */
/** True when the Link session's phase lock is holding `deck` right now. */
export function linkHoldsDeck(deck: number): boolean {
	return _timer !== null && _locks.has(deck as DeckId);
}

/**
 * NUDGE-09: move the phase `deck` holds against the session by `deltaMs`
 * (positive = ahead). Writes NO tempo: the lock's own trims walk the deck to
 * the new phase and then hold it there. False when the lock does not hold `deck`.
 */
export function nudgeLinkOffset(deck: number, deltaMs: number): boolean {
	if (!Number.isFinite(deltaMs))
		throw new RangeError(`link nudge: offset must be finite, got ${deltaMs}`);
	if (!linkHoldsDeck(deck)) return false;
	const id = deck as DeckId;
	const stableId = deckStates[id].stable_id;
	_heldOffsets.set(id, { stableId, ms: linkHeldOffsetMs(id) + deltaMs });
	return true;
}

/** The held offset for `deck`, 0 when none (another deck, another track). */
export function linkHeldOffsetMs(deck: number): number {
	const held = _heldOffsets.get(deck as DeckId);
	return held === undefined || held.stableId !== deckStates[deck as DeckId].stable_id ? 0 : held.ms;
}

/** Per deck the Link hold is running for right now: the await it is in, how long it has
 * been in flight, and the longest any hold on that deck has taken this session (ms). */
export interface LinkHoldDiagnostic {
	stage: HoldStage | null;
	inFlightMs: number;
	maxMs: number;
	/** Since the last hold on this deck STARTED (ms): a deck nobody is holding grows this. */
	sinceLastHoldMs: number;
}

export function linkHoldDiagnostics(): Record<number, LinkHoldDiagnostic> {
	const now = _now();
	const out: Record<number, LinkHoldDiagnostic> = {};
	for (const deck of new Set<DeckId>([
		..._inFlight.keys(),
		..._maxHoldMs.keys(),
		..._lastHoldStartMs.keys()
	])) {
		const flight = _inFlight.get(deck);
		const inFlightMs = flight === undefined ? 0 : now - flight.startedAtMs;
		out[deck] = {
			stage: flight?.stage ?? null,
			inFlightMs,
			maxMs: Math.max(_maxHoldMs.get(deck) ?? 0, inFlightMs),
			sinceLastHoldMs: now - (_lastHoldStartMs.get(deck) ?? now)
		};
	}
	return out;
}

export function linkSessionOwnsTempo(): boolean {
	return _timer !== null;
}

/** Whether a play press should wait for the next session bar (the maintainer: default with a peer; Shift+play = instant). */
export function linkQuantizedPlayDefault(): boolean {
	return _timer !== null && linkSession.connected && linkSession.peers > 0;
}

/** Why `deck`'s pitch/tempo control is locked right now, or null when the DJ may move it. */
export function linkTempoLockReason(deck: number): string | null {
	if (_timer === null || !linkSession.connected || linkSession.role !== 'following') return null;
	if (linkSession.lockedDeck !== deck || !_locks.has(deck as DeckId)) return null;
	return "FOLLOWING the Link session: this deck's tempo is the session's. Take over (ON AIR) to set it yourself.";
}

// ------------------------------------------------------------------ clocks

function _now(): number {
	return performance.now();
}

function _recordPing(sentMs: number, recvMs: number, linkUs: number): void {
	_pings.push({ sentMs, recvMs, linkUs });
	if (_pings.length > LINK_PING_WINDOW) _pings = _pings.slice(-LINK_PING_WINDOW);
	_offset = estimateClockOffset(_pings);
	linkSession.offsetMs = _offset === null ? null : _offset.offsetUs / 1000;
	linkSession.offsetJitterMs = _offset?.jitterMs ?? null;
	linkSession.rttMs = _offset?.rttMs ?? null;
}

/** The output timestamp, or null while the device is still warming up (no presented output yet). */
function _outputStamp(): { contextTime: number; performanceTime: number } | null {
	const stamp = _engine?.outputTimestamp() ?? null;
	const { contextTime, performanceTime } = stamp ?? {};
	return contextTime === undefined || performanceTime === undefined || performanceTime === 0
		? null
		: { contextTime, performanceTime };
}

/** Link host time (us) at which audio scheduled at context time `t` is heard, or null. */
function _linkUsAtAudioTime(t: number): number | null {
	const stamp = _outputStamp();
	if (stamp === null || _offset === null) return null;
	return perfMsToLinkUs(audioTimeToPerfMs(t, stamp), _offset);
}

function _audioTimeAtLinkUs(us: number): number | null {
	const stamp = _outputStamp();
	if (stamp === null || _offset === null) return null;
	return perfMsToAudioTime(linkUsToPerfMs(us, _offset), stamp);
}

/** B2BSLO-05: this page's Link host time estimate now (us), or null before the first clock ping. */
export function linkNowUs(): number | null {
	return _offset === null ? null : perfMsToLinkUs(_now(), _offset);
}

/** WAVEOVL-03: the session beat at page time `perfMs`, read straight off the timeline line
 * (start_us, bpm) through the min-RTT ping offset, or null unless connected with both. Unlike
 * `linkBeatNow`, which re-anchors on each 4 Hz poll's beat at the frame that first sees it
 * (so every poll's transport latency lands as a step), this is a continuous function of
 * page time; the waveform phrase lines and the sync lane paint from it. */
export function linkTimelineBeatAtPerfMs(perfMs: number): number | null {
	if (!linkSession.connected || _timeline === null || _offset === null) return null;
	return beatAtLinkUs(_timeline, perfMsToLinkUs(perfMs, _offset));
}

/** P2-10: the session beat the ROOM hears at page time `perfMs`. The playhead shows what the room
 * hears, `masterDelayMs` (CUEOUT-14 room delay) after the render clock, so the phrase lines and
 * the LINK lane read the beat at that same moment. */
export function linkHeardBeatAtPerfMs(perfMs: number, masterDelayMs: number): number | null {
	if (!Number.isFinite(masterDelayMs) || masterDelayMs < 0)
		throw new RangeError(`linkHeardBeatAtPerfMs: master delay ${masterDelayMs} ms`);
	return linkTimelineBeatAtPerfMs(perfMs - masterDelayMs);
}

/** The session beat heard at AudioContext time `t`, or null without a clock, timeline or engine. */
export function linkBeatAtAudioTime(t: number): number | null {
	if (_timeline === null) return null;
	const us = _linkUsAtAudioTime(t);
	return us === null ? null : beatAtLinkUs(_timeline, us);
}

// ------------------------------------------------------------------- decks

function _beats(deck: DeckId) {
	return deckStates[deck].anlz?.beatgrid.beats ?? [];
}

function _masterDeck(): DeckId | null {
	return (
		DECK_IDS.find(
			(deck) => deckStates[deck].is_master && deckStates[deck].playing && _beats(deck).length > 1
		) ?? null
	);
}

function _message(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

/** Beat-phase error of `deck` vs the session at a schedulable context time (ms), plus its
 * whole-beat bar offset, which the lock reports and never walks (LINK-15, WP8 P1-3). The bar is
 * `barPhaseBeats` past the Link bar: 0 for the MASTER (LINK-103 reports it against the Link
 * bar), the lane's MASTER-grid bar for a BEAT SYNC follower (LINK-108), so a follower started
 * on the lane's red line reads no bar offset. */
function _measure(
	deck: DeckId,
	barPhaseBeats: number
): { errorMs: number; barOffsetBeats: number; atUs: number; beatMs: number } | null {
	if (_engine === null || _timeline === null) return null;
	const audioNow = _engine.contextNow();
	if (audioNow === null) return null; // LINKCTX-01: no audio graph yet, nothing to measure
	const t = audioNow + MEASURE_AHEAD_S;
	const us = _linkUsAtAudioTime(t);
	if (us === null) return null;
	const position = _engine.positionSec(deck, t);
	const deckPhase = deckBarPhase(_beats(deck), position);
	if (deckPhase === null) return null;
	// PLAY-29: a half- or double-time deck is measured in its own beats (Beat Sync's fold).
	const normalization = _normalization(deck, position);
	const deckBpm = _timeline.bpm * normalization;
	const { beatErrorBeats, barOffsetBeats } = splitBarError(
		foldedPhaseErrorBeats(deckPhase, beatAtLinkUs(_timeline, us) - barPhaseBeats, normalization)
	);
	return {
		errorMs: beatsToMs(beatErrorBeats, deckBpm),
		barOffsetBeats,
		atUs: us,
		beatMs: beatsToMs(1, deckBpm)
	};
}

/**
 * LINK-114 (the maintainer live on silver Mon 12 Oct 2026 23:38: "their phase is syncing to the second
 * beat/bar not the 1st"): a BAR-mode deck (`sync_mode` 'bar', the default) that the hold has
 * beat-locked a whole number of beats off its bar is put on the bar ONCE per play, by a
 * phase-keeping beat jump of `-barOffsetBeats` deck beats. The hold itself still never walks a
 * bar with trims (LINK-15: 23 to 47 s of flam); a jump keeps every kick on the beat. A BEAT-mode
 * deck keeps the reported offset, as before. True when it jumped.
 */
async function _placeOnBar(deck: DeckId, barOffsetBeats: number): Promise<boolean> {
	const stableId = deckStates[deck].stable_id;
	if (_barPlaced.has(deck) && _barPlaced.get(deck) === stableId) return false;
	_barPlaced.set(deck, stableId);
	const jumped = barOffsetBeats !== 0 && _engine !== null;
	_lastBarPlacement = { deck, bar_offset_beats: barOffsetBeats, jumped, at_ms: _now() };
	if (!jumped || _engine === null) return false;
	_markStage(deck, 'bar');
	await _engine.beatJump(deck, -barOffsetBeats);
	return true;
}

/** LINK-114: one snapshot, at ONE context time, of every playing gridded deck's bar phase
 * against the Link bar and the lane bar: the lock's own view, so no sampling skew between the
 * deck clock and the Link clock (the ui-mirror's `beat_at_position` and `beat` are read at
 * different moments). Null without an engine, a timeline or a measured clock. */
export function linkDeckBarPhases(): {
	at_context_s: number;
	link_us: number;
	link_beat_in_bar: number;
	lane_bar_phase_beats: number;
	decks: Record<
		string,
		{
			sync_mode: 'bar' | 'beat';
			is_master: boolean;
			deck_beat_in_bar: number;
			beat_error_beats: number;
			bar_offset_vs_link_beats: number;
			bar_offset_vs_lane_beats: number;
		}
	>;
} | null {
	if (_engine === null || _timeline === null) return null;
	const t = _engine.contextNow();
	if (t === null) return null; // LINKCTX-01: no audio graph yet (the view says why)
	const us = _linkUsAtAudioTime(t);
	if (us === null) return null;
	const sessionBeat = beatAtLinkUs(_timeline, us);
	const lanePhase = phaseOf(linkLaneGrid(_now()).anchorBeat, LINK_QUANTUM);
	const decks: Record<string, NonNullable<ReturnType<typeof linkDeckBarPhases>>['decks'][string]> =
		{};
	for (const deck of DECK_IDS) {
		const st = deckStates[deck];
		if (!st.playing || _beats(deck).length < 2) continue;
		const position = _engine.positionSec(deck, t);
		const deckPhase = deckBarPhase(_beats(deck), position);
		if (deckPhase === null) continue;
		const normalization = _normalization(deck, position);
		const vsLink = splitBarError(foldedPhaseErrorBeats(deckPhase, sessionBeat, normalization));
		const vsLane = splitBarError(
			foldedPhaseErrorBeats(deckPhase, sessionBeat - lanePhase, normalization)
		);
		decks[String(deck)] = {
			sync_mode: st.sync_mode,
			is_master: st.is_master,
			deck_beat_in_bar: deckPhase,
			beat_error_beats: vsLink.beatErrorBeats,
			bar_offset_vs_link_beats: vsLink.barOffsetBeats,
			bar_offset_vs_lane_beats: vsLane.barOffsetBeats
		};
	}
	return {
		at_context_s: t,
		link_us: us,
		link_beat_in_bar: phaseOf(sessionBeat, LINK_QUANTUM),
		lane_bar_phase_beats: lanePhase,
		decks
	};
}

/** LINK-114: is the hold tick alive? Its age, the MASTER it would lock now, and a re-anchor in
 * flight, so a frozen `locked_deck` reads as frozen rather than as a lock. */
export function linkHoldTickHealth(): {
	hold_tick_age_ms: number | null;
	master_deck_now: number | null;
	reanchor_in_flight_ms: number | null;
	last_bar_placement: {
		deck: number;
		bar_offset_beats: number;
		jumped: boolean;
		at_ms: number;
	} | null;
} {
	const now = _now();
	return {
		last_bar_placement: _lastBarPlacement === null ? null : { ..._lastBarPlacement },
		hold_tick_age_ms: Number.isFinite(_lastHoldTickMs) ? now - _lastHoldTickMs : null,
		master_deck_now: _masterDeck(),
		reanchor_in_flight_ms: _reanchorFlight === null ? null : now - _reanchorFlight.startedAtMs
	};
}

/** What `deck`'s base tempo is to the session: half time, double time or 1 (PLAY-29). */
function _normalization(deck: DeckId, positionSec: number): 0.5 | 1 | 2 {
	if (_timeline === null) return 1;
	const gridBpm = gridBpmAt(_beats(deck), positionSec);
	return gridBpm === null
		? 1
		: linkTempoNormalization(gridBpm * deckStates[deck].pitch, _timeline.bpm);
}

/** The deck ratio that holds `gridBpm` on the session tempo, folded to half or double time by
 * Beat Sync's rule, or null when no fold fits the deck's pitch range. BSYNC-01: null is never
 * written (it was, so the fader refused it with a raw RangeError banner on every poll). */
function _followRatio(deck: DeckId, sessionBpm: number, gridBpm: number): number | null {
	return linkFollowRatio(sessionBpm, gridBpm, pitchRanges[deck])?.ratio ?? null;
}

/** BSYNC-01: why `deck` cannot follow `sessionBpm`, in the words the deck badge and mirror show. */
function _outOfRangeNote(deck: DeckId, sessionBpm: number, gridBpm: number): string {
	return `deck ${deck} (${gridBpm.toFixed(1)} BPM) cannot reach the Link tempo ${sessionBpm.toFixed(2)} BPM inside its +-${pitchRanges[deck]}% pitch range, even at half or double time: it plays at its own tempo`;
}

// -------------------------------------------------------------- lock loop

async function _holdPhase(
	deck: DeckId,
	role: LinkRole,
	view: LinkDeckView,
	setBase: (ratio: number) => Promise<unknown>
): Promise<void> {
	if (_engine === null || _timeline === null) return;
	const epoch = _sessionEpoch;
	const st = deckStates[deck];
	let lock = _locks.get(deck);
	// New, or someone else moved the BASE (the DJ's fader ON AIR, a Beat Sync re-anchor): new base.
	// st.pitch is the base only (TEMPO-OFFSET-01): our own trims never show up here.
	if (lock === undefined || Math.abs(st.pitch - lock.sent) > 1e-6) {
		// A new hold starts with no trim (a retired hold drops its own); after another writer's
		// base the old trim's rate is unknown, so the next decision is sent whatever it is.
		lock = { base: st.pitch, sent: st.pitch, trim: lock === undefined ? st.pitch : null };
		_locks.set(deck, lock);
	}
	const audioNow = _engine.contextNow();
	if (audioNow === null) return; // LINKCTX-01: no audio graph, so no deck is playing to hold
	const position = _engine.positionSec(deck, audioNow);
	const gridBpm = gridBpmAt(_beats(deck), position);
	if (gridBpm === null) return;
	if (role === 'following') {
		const required = _followRatio(deck, _timeline.bpm, gridBpm);
		if (required === null) {
			view.lockState = 'out_of_range';
			view.rangeNote = _outOfRangeNote(deck, _timeline.bpm, gridBpm);
			view.phaseErrorMs = null;
			view.barOffsetBeats = null;
			_retireLock(deck); // not held: no Link trim may stay on it either (TEMPO-OFFSET-01)
			return;
		}
		view.rangeNote = null;
		if (Math.abs(required / lock.base - 1) > BASE_EQUAL_RTOL) {
			_markStage(deck, 'base');
			const sessionBpm = _timeline.bpm;
			await setBase(required);
			if (epoch !== _sessionEpoch) return;
			// `sent` is what the deck took (a pitch step may round it), so the next
			// tick does not read our own follow as the DJ moving the fader.
			_locks.set(deck, { base: required, sent: deckStates[deck].pitch, trim: null });
			if (view === linkSession) noteLinkTempo('tempo_applied', sessionBpm, deck); // B2BSLO-03
			view.lockState = 'locking';
			return;
		}
	} else {
		_markStage(deck, 'lead');
		if (await _leadTempo(deck, gridBpm)) return;
		if (epoch !== _sessionEpoch) return;
	}
	_markStage(deck, 'measure');
	const measured = _measure(
		deck,
		view === linkSession ? 0 : phaseOf(linkLaneGrid(_now()).anchorBeat, LINK_QUANTUM)
	);
	view.phaseErrorMs = measured?.errorMs ?? null;
	view.barOffsetBeats = measured?.barOffsetBeats ?? null;
	if (measured === null) {
		view.lockState = 'searching';
		return;
	}
	// NUDGE-09: the error against the HELD phase (session + the DJ's offset),
	// wrapped to the nearest beat so an offset never walks a whole beat.
	const beatMs = measured.beatMs;
	const held = measured.errorMs - linkHeldOffsetMs(deck);
	const errorMs = held - beatMs * Math.round(held / beatMs);
	view.phaseErrorMs = errorMs;
	const abs = Math.abs(errorMs);
	view.lockState =
		abs <= LOCKED_MS ? 'locked' : abs <= LINK_FINE_NUDGE_MS * 2 ? 'drift' : 'locking';
	if (
		view.lockState === 'locked' &&
		deckStates[deck].sync_mode === 'bar' &&
		(await _placeOnBar(deck, measured.barOffsetBeats))
	) {
		if (epoch !== _sessionEpoch) return;
		view.barOffsetBeats = 0;
		return; // the position moved: the next hold measures from it
	}
	if (view === linkSession) {
		// B2BSLO-02: the master deck's held error, stamped at the Link time it was measured for.
		const stamp = {
			t_link_us: measured.atUs,
			session_beat: beatAtLinkUs(_timeline, measured.atUs)
		};
		noteLinkPhase(stamp, { role, lockState: view.lockState, deck, bpm: _timeline.bpm, errorMs });
	}
	const nudge = chaseActive(deck, performance.now())
		? _chaseNudge(errorMs, lock.base)
		: decideLinkNudge({
				errorMs,
				baseTempo: lock.base,
				sessionBpm: _timeline.bpm,
				pitchRangePct: pitchRanges[deck]
			});
	const trim = lock.trim;
	if (
		trim === null ||
		Math.abs(nudge.tempo / trim - 1) > TRIM_RESEND ||
		(nudge.action === 'base' && nudge.tempo !== trim)
	) {
		lock.trim = nudge.tempo;
		_markStage(deck, 'trim');
		await _engine.trimTempo(deck, nudge.tempo);
	}
}

/** JOGWHEEL-02: while the DJ nudges, close the held offset over 0.4 s with a bend clamped at 8%.
 * The bend is a temporary offset on the base, so its limit is its own, never the fader range
 * (TEMPO-OFFSET-02): a deck whose base sits at the fader's edge still bends both ways. */
function _chaseNudge(
	errorMs: number,
	baseTempo: number
): { action: 'base' | 'trim'; tempo: number } {
	const bend = chaseBend(errorMs);
	if (bend === 0) return { action: 'base', tempo: baseTempo };
	return { action: 'trim', tempo: baseTempo * (1 + bend) };
}

function _markStage(deck: DeckId, stage: HoldStage): void {
	const flight = _inFlight.get(deck);
	if (flight !== undefined) flight.stage = stage;
}

interface _Hold {
	deck: DeckId;
	view: LinkDeckView;
	run: () => Promise<void>;
}

/**
 * Start every hold whose deck has none in flight, all at once, and wait at most
 * HOLD_WAIT_MS for them. A hold still running is left to finish on its own and its
 * deck is skipped by later polls until it does (never two schedules in flight on one
 * deck); one in flight past HOLD_STALL_REPORT_MS is reported. Returns the errors,
 * including failures of holds that finished after an earlier poll stopped waiting.
 */
async function _runHolds(holds: readonly _Hold[]): Promise<string[]> {
	const errors: string[] = [];
	const started: Promise<void>[] = [];
	const now = _now();
	for (const hold of holds) {
		const flight = _inFlight.get(hold.deck);
		if (flight !== undefined) {
			const ms = now - flight.startedAtMs;
			if (ms > HOLD_STALL_REPORT_MS)
				errors.push(
					`deck ${hold.deck} Link hold: ${flight.stage} has not returned for ${(ms / 1000).toFixed(1)} s`
				);
			continue;
		}
		const epoch = _sessionEpoch;
		const record = { stage: 'measure' as HoldStage, startedAtMs: now };
		_inFlight.set(hold.deck, record);
		_lastHoldStartMs.set(hold.deck, now);
		started.push(
			hold
				.run()
				.then(
					() => undefined,
					(cause: unknown) => {
						if (epoch !== _sessionEpoch) return;
						hold.view.lockState = 'lost';
						_holdErrors.push(`deck ${hold.deck}: ${_message(cause)}`);
					}
				)
				.finally(() => {
					const ms = _now() - record.startedAtMs;
					if (ms > (_maxHoldMs.get(hold.deck) ?? 0)) _maxHoldMs.set(hold.deck, ms);
					if (_inFlight.get(hold.deck) === record) _inFlight.delete(hold.deck);
				})
		);
	}
	let timer: ReturnType<typeof setTimeout> | null = null;
	await Promise.race([
		Promise.allSettled(started),
		new Promise<void>((resolve) => {
			timer = setTimeout(resolve, HOLD_WAIT_MS);
		})
	]);
	if (timer !== null) clearTimeout(timer);
	const failed = _holdErrors;
	_holdErrors = [];
	return [...failed, ...errors];
}

/** The master's base goes through the tempo command, so its fader and followers' UI move with it. */
function _setMasterBase(deck: DeckId): (ratio: number) => Promise<unknown> {
	return (ratio) => {
		if (_dispatchTempo === null) throw new Error('Link follow has no tempo dispatcher installed');
		return _dispatchTempo({ type: 'tempo', deck, ratio });
	};
}

/** A BEAT SYNC follower's base goes through the engine's tempo-only BASE write: the engine
 * refuses a tempo command on a deck Beat Sync owns, and this never seeks. */
function _setFollowerBase(deck: DeckId): (ratio: number) => Promise<unknown> {
	return (ratio) => {
		if (_engine === null) throw new Error('Link follow has no engine installed');
		const range = pitchRanges[deck];
		if (Math.abs(ratio - 1) * 100 > range + 1e-9) {
			throw new Error(
				`deck ${deck} cannot reach the Link session tempo inside its +-${range}% pitch range`
			);
		}
		return _engine.setBaseTempo(deck, ratio);
	};
}

/** Every playing BEAT SYNC deck other than `master`, each with its own lock and view;
 * the locks of decks no longer held are retired. */
function _beatSyncFollowerHolds(master: DeckId | null): _Hold[] {
	const followers = DECK_IDS.filter(
		(deck) =>
			deck !== master &&
			linkSession.armed?.deck !== deck &&
			deckStates[deck].playing &&
			effectiveBeatSync(deckStates[deck]) &&
			_beats(deck).length > 1
	);
	for (const deck of [..._locks.keys()])
		if (deck !== master && !followers.includes(deck)) _retireLock(deck);
	const views: Record<number, LinkDeckView> = {};
	for (const deck of followers)
		views[deck] = {
			...(linkSession.followers[deck] ?? {
				lockState: 'searching',
				phaseErrorMs: null,
				barOffsetBeats: null
			})
		};
	linkSession.followers = views;
	// Write through the store's own (reactive) objects, also after this poll returns.
	return followers.map((deck) => {
		const view = linkSession.followers[deck];
		return { deck, view, run: () => _holdPhase(deck, 'following', view, _setFollowerBase(deck)) };
	});
}

/**
 * ON AIR tempo. A session tempo change this page did not propose is a peer's
 * (Link is last-writer-wins): FOLLOW it and say so, never fight it. Otherwise
 * a deck tempo the session does not have yet (the DJ moved the fader) is
 * proposed, then nothing is decided until the session reports it (or 8 polls),
 * so a late status is not read as a peer move. True when it acted.
 */
async function _leadTempo(deck: DeckId, gridBpm: number): Promise<boolean> {
	const lock = _locks.get(deck);
	if (_timeline === null || lock === undefined) return false;
	const sessionBpm = _timeline.bpm;
	const previous = _previousSessionBpm;
	_previousSessionBpm = sessionBpm;
	if (_proposal !== null) {
		_proposal.polls += 1;
		if (
			Math.abs(sessionBpm - _proposal.bpm) <= LINK_TEMPO_TOLERANCE_BPM ||
			_proposal.polls >= PROPOSAL_SETTLE_POLLS
		)
			_proposal = null;
		return true;
	}
	if (previous !== null && Math.abs(sessionBpm - previous) > LINK_TEMPO_TOLERANCE_BPM) {
		if (_dispatchTempo === null) throw new Error('Link follow has no tempo dispatcher installed');
		const ratio = _followRatio(deck, sessionBpm, gridBpm);
		if (ratio === null) {
			linkSession.tempoNotice = `Peer changed tempo to ${sessionBpm.toFixed(2)}: ${_outOfRangeNote(deck, sessionBpm, gridBpm)}`;
			return true;
		}
		await _dispatchTempo({ type: 'tempo', deck, ratio });
		_locks.set(deck, { base: ratio, sent: deckStates[deck].pitch, trim: null });
		linkSession.tempoNotice = `Peer changed tempo to ${sessionBpm.toFixed(2)}`;
		return true;
	}
	// PLAY-29: a deck at half or double time already plays the session tempo.
	const playedBpm = gridBpm * lock.base;
	const deckBpm = playedBpm / linkTempoNormalization(playedBpm, sessionBpm);
	if (Math.abs(sessionBpm - deckBpm) > LINK_TEMPO_TOLERANCE_BPM) {
		await _proposeTempo(deckBpm, deck);
		_proposal = { bpm: deckBpm, polls: 0 };
		return true;
	}
	return false;
}

/** Propose `bpm` to Link and record the proposal (B2BSLO-03), stamped and recorded when it LEAVES
 * this page, before the answer: a POST whose answer is lost may still have moved the session, and
 * a proposal that never landed counts as never applied (inf) rather than vanishing. */
async function _proposeTempo(bpm: number, deck: number | null): Promise<void> {
	noteLinkTempo('tempo_proposed', bpm, deck, continuityStamp());
	await proposeLinkTempo(bpm);
}

function _publish(clock: LinkClock): void {
	linkSession.enabled = clock.enabled;
	linkSession.connected = clock.connected;
	// B2BRELAY-07: the session's partners are Link's own peers plus the one the Link relay carries
	// while the network blocks Link multicast (ADR-0129); a silent relay partner reads 0, so a
	// partition holds the tempo like any Link drop (ADR-0124).
	linkSession.peers = (clock.peers ?? 0) + (clock.relay_peers ?? 0);
	linkSession.bpm = clock.bpm;
	linkSession.quantum = clock.quantum;
	linkSession.beat = clock.beat;
	linkSession.phase = clock.phase;
}

/** LINKROLE-01: the engine changed the role (a later take-over by the peer made it follow, or the
 * CLI or an agent asked for ON AIR): act on it as the button does, and show the engine's reason. */
async function _onRoleFromServer(clock: LinkClock, epochAtRequest: number): Promise<void> {
	_tookSeq = clock.took_seq ?? null;
	_engineId = clock.engine_id ?? null;
	_laneLead = clock.lane_lead ?? null;
	if (clock.role === linkSession.role || epochAtRequest !== _roleEpoch) return;
	if (clock.role === 'on_air') await _alignAsOnAir();
	else {
		linkSession.role = 'following';
		linkSession.roleReason = clock.role_reason ?? null;
	}
}

// ------------------------------------------------------- lane grid (MASTER)

/** Deck beats in a phrase (4 bars). */
const PHRASE_DECK_BEATS = LINK_QUANTUM * LINK_PHRASE_BARS;

/** A MASTER whose base tempo is further than this from the session's (after the half/double fold)
 * is not on the session grid yet: its beats slide past the session's, so its anchor would too. */
const MASTER_GRID_TEMPO_RTOL = 0.005;

/** LINK-108: the MASTER grid `deck` puts on the session at `positionSec` (its phrase start, to the
 * whole session beat, in this laptop's count) when `sessionBeat` is the session beat there, or
 * null when the deck is not playing on a grid at the session tempo. */
function _deckPhraseAnchor(deck: DeckId, positionSec: number, sessionBeat: number): number | null {
	const st = deckStates[deck];
	const beats = _beats(deck);
	if (!st.playing || beats.length < 2 || _timeline === null) return null;
	const gridBpm = gridBpmAt(beats, positionSec);
	if (gridBpm === null) return null;
	const normalization = _normalization(deck, positionSec);
	if (Math.abs((gridBpm * st.pitch) / (_timeline.bpm * normalization) - 1) > MASTER_GRID_TEMPO_RTOL)
		return null;
	const phrase = deckPhrasePosition(beats, positionSec, PHRASE_DECK_BEATS, st.anlz?.phrases ?? []);
	if (phrase === null) return null;
	return masterPhraseAnchorBeat({
		sessionBeat,
		deckPhraseBeats: phrase,
		sessionBeatsPerDeckBeat: 1 / normalization,
		quantum: LINK_QUANTUM
	});
}

const LINK_COUNT_GRID: LaneGridOwn = { anchorBeat: 0, source: 'link' };

/** This laptop's OWN grid: its MASTER deck's phrase, else its raw Link count (the fallback). */
function _ownLaneGrid(): LaneGridOwn {
	const master = _masterDeck();
	if (master === null || _engine === null || _timeline === null) return LINK_COUNT_GRID;
	const t = _engine.contextNow();
	if (t === null) return LINK_COUNT_GRID; // LINKCTX-01: no audio clock, so no MASTER grid to read
	const us = _linkUsAtAudioTime(t);
	if (us === null) return LINK_COUNT_GRID;
	const anchorBeat = _deckPhraseAnchor(
		master,
		_engine.positionSec(master, t),
		beatAtLinkUs(_timeline, us)
	);
	return anchorBeat === null ? LINK_COUNT_GRID : { anchorBeat, source: 'master' };
}

/** The peer's own grid mapped onto this laptop's count at the moment the peer sampled it, or
 * null with no live claim (no answer, stale, an older page without `source`/`bar_phase_beats`). */
function _peerLaneSide(nowMs: number): LaneGridOwn | null {
	const answer = peerDecks.answer;
	const claim = answer?.link_phrase ?? null;
	if (answer === null || claim === null) return null;
	if (claim.source === undefined || claim.bar_phase_beats === undefined) return null;
	if (peerDecks.receivedAtMs === null || !peerFreshness(peerDecks, nowMs).live) return null;
	const sampledAtMs = peerDecks.receivedAtMs - (peerDecks.rttMs ?? 0) / 2 - answer.mirror_age_ms;
	const localBeat = linkTimelineBeatAtPerfMs(sampledAtMs);
	if (localBeat === null) return null;
	return {
		anchorBeat: laneAnchorFromPeer(
			localBeat,
			claim.beat_in_phrase,
			claim.bar_phase_beats,
			LINK_QUANTUM
		),
		source: claim.source
	};
}

// One resolution per frame: the lane and every row ask with the same rAF timestamp.
let _laneGridAtMs = Number.NaN;
let _laneGrid: LaneGrid = { ...LINK_COUNT_GRID, from: 'self' };

/**
 * LINK-108 / LINK-113: the grid the LINK lane and every row's phrase lines draw, in this
 * laptop's raw count: the leading laptop's MASTER deck (the engine names the leader, LINKLANE-01),
 * else the other laptop's MASTER, else the leader's Link count.
 */
export function linkLaneGrid(nowMs: number): LaneGrid {
	if (nowMs === _laneGridAtMs) return _laneGrid;
	const own = _ownLaneGrid();
	_laneGrid = resolveLaneGrid(own, _peerLaneSide(nowMs), _laneLead);
	_laneGridAtMs = nowMs;
	return _laneGrid;
}

/** What this laptop publishes for its partner (ui-mirror `link_session.phrase`, read as
 * now-playing `link_phrase`): its OWN grid, never the resolved one, so two laptops cannot echo
 * each other's choice. Null without a measured clock. */
export function linkPhraseClaim(nowMs: number): LaneGridClaim | null {
	const beat = linkTimelineBeatAtPerfMs(nowMs);
	return beat === null ? null : laneGridClaim(beat, _ownLaneGrid(), LINK_QUANTUM);
}

/** LINKROLE-01: the engine's claim as this page last read it, for the ui-mirror
 * (`link_session.take_over`). A read-out only: the other laptop reads the ENGINE's claim. */
export function linkTakeOverClaim(): {
	role: LinkRole;
	took_seq: number | null;
	peer_id: string | null;
} {
	return {
		role: linkSession.role,
		took_seq: linkSession.role === 'on_air' ? _tookSeq : null,
		peer_id: _engineId
	};
}

async function _poll(): Promise<void> {
	if (_polling) return;
	_polling = true;
	const session = _sessionEpoch;
	try {
		const sentMs = _now();
		const epoch = _roleEpoch;
		let clock: LinkClock;
		try {
			clock = await getLinkClock();
			// A read that outlived its session (stop, or stop + start) is dropped.
			if (session !== _sessionEpoch) return;
		} catch (error) {
			if (session !== _sessionEpoch) return;
			linkSession.connected = false;
			const message = _message(error);
			if (
				error instanceof ApiError &&
				error.status === 503 &&
				message.includes('has not reported the session yet')
			) {
				linkSession.lockState = 'searching'; // just joined: Carabiner has not sent its first status
				return;
			}
			linkSession.lockState =
				error instanceof ApiError && error.status === 503 ? 'no_carabiner' : 'lost';
			linkSession.lastError = message;
			return;
		}
		_recordPing(sentMs, _now(), clock.link_now_us);
		_publish(clock);
		if (!clock.enabled) {
			_clockOkAtMs = null;
			linkSession.lockState = 'off';
			return;
		}
		if (!clock.connected || clock.start_us === null || clock.bpm === null) {
			_clockOkAtMs = null;
			linkSession.lockState = 'no_carabiner';
			linkSession.lastError = clock.error;
			return;
		}
		const next: LinkTimeline = { startUs: clock.start_us, bpm: clock.bpm };
		if (tabWritesHeld()) {
			// MULTITAB-02: a follower tab reads the clock and never acts on the role. Acting
			// ran a take-over with no decks, so the leader's own timeline force then read
			// here as a peer's jump and this tab posted FOLLOWING over the leader. The local
			// role is left alone, so a promoted tab takes ON AIR over properly.
			_timeline = next;
			_timelineAtUs = clock.link_now_us;
			_clockOkAtMs = _now();
			return;
		}
		if (_timeline !== null && _timelineAtUs !== null) {
			const jump = detectTimelineJump(_timeline, next, _timelineAtUs, clock.link_now_us);
			if (
				jump.kind === 'jump' &&
				_now() - _selfForceAtMs > SELF_FORCE_GRACE_MS &&
				linkSession.role === 'on_air'
			) {
				// Also fires on a peer's downbeat reset (Traktor "Reset Downbeat"); the drop only nudges, never snaps.
				// LINKROLE-03: the engine decides whether this jump demotes (a FOLLOWING partner did not take over).
				const reason = `Session timeline jumped ${jump.jumpBeats.toFixed(2)} beats (another peer moved it): now FOLLOWING`;
				_roleEpoch += 1;
				const verdict = await reportLinkTimelineJump(reason);
				_tookSeq = verdict.took_seq ?? null;
				if (verdict.role === 'following') {
					linkSession.role = 'following';
					linkSession.roleReason = verdict.role_reason ?? reason;
				}
			}
		}
		const seenBpm = _timeline?.bpm ?? null;
		_timeline = next;
		_timelineAtUs = clock.link_now_us;
		_clockOkAtMs = _now();
		if (seenBpm !== null && Math.abs(next.bpm - seenBpm) > LINK_TEMPO_TOLERANCE_BPM)
			noteLinkTempo('tempo_seen', next.bpm, linkSession.lockedDeck);
		await _onRoleFromServer(clock, epoch);
		await _holdTick();
	} catch (error) {
		if (session === _sessionEpoch) linkSession.lastError = _message(error);
	} finally {
		if (session === _sessionEpoch) {
			_polling = false;
			if (_pollAgain) {
				_pollAgain = false;
				void _poll();
			}
		}
	}
}

/** LINK-118: the engine said the session tempo or timeline moved (or the bus may have missed
 * that): read the clock now rather than at the next 4 Hz poll, coalesced with a read in flight. */
function _requestPoll(): void {
	if (_timer === null) return;
	if (_polling) {
		_pollAgain = true;
		return;
	}
	void _poll();
}

/** Hold the master and every BEAT SYNC deck on the last good session timeline. Runs at
 * the end of each poll, and from `_holdTimer` while a poll is stuck on a slow clock read. */
async function _holdTick(): Promise<void> {
	if (_holding) return;
	_holding = true;
	const session = _sessionEpoch;
	_lastHoldTickMs = _now();
	try {
		if (_clockOkAtMs === null) return;
		const staleMs = _now() - _clockOkAtMs;
		if (rustMode.enabled) {
			linkSession.lockState = 'searching';
			linkSession.lastError = 'B2B phase lock needs the Web Audio engine (Settings > Audio engine)';
			return;
		}
		const deck = _masterDeck();
		for (const id of DECK_IDS) if (!deckStates[id].playing) _barPlaced.delete(id);
		if (deck !== null && linkSession.armed?.deck !== deck) await _boundedReanchor(deck);
		if (session !== _sessionEpoch) return;
		linkSession.lockedDeck = deck;
		const holds = _beatSyncFollowerHolds(deck);
		if (deck === null) {
			linkSession.phaseErrorMs = null;
			linkSession.barOffsetBeats = null;
			linkSession.lockState = linkSession.peers === 0 ? 'no_peers' : 'searching';
		} else if (linkSession.armed?.deck !== deck) {
			// An armed deck reads playing before its scheduled start; measuring it would trim a deck that is not moving yet.
			const role = linkSession.role;
			holds.unshift({
				deck,
				view: linkSession,
				run: () => _holdPhase(deck, role, linkSession, _setMasterBase(deck))
			});
		}
		const errors = await _runHolds(holds);
		if (deck !== null && linkSession.peers === 0 && linkSession.lockState === 'locked')
			linkSession.lockState = 'no_peers';
		const reanchorMs = _reanchorFlight === null ? 0 : _now() - _reanchorFlight.startedAtMs;
		if (reanchorMs > HOLD_STALL_REPORT_MS)
			errors.push(
				`Link bar re-anchor on the new master has not returned for ${(reanchorMs / 1000).toFixed(1)} s (the decks are still held)`
			);
		const staleS = (staleMs / 1000).toFixed(1);
		// LINKCLOCK-01: the clock trouble is a field; the message is for people (and is one of several).
		linkSession.clockIssue =
			staleMs > _clockSilentMs ? 'silent' : staleMs > LINK_CLOCK_SLOW_REPORT_MS ? 'slow' : null;
		if (linkSession.clockIssue === 'silent')
			errors.push(
				`Link clock has not answered for ${staleS} s: holding on the last session timeline`
			);
		else if (linkSession.clockIssue === 'slow')
			errors.push(`Link clock slow (${staleS} s): holding on the last session timeline`);
		linkSession.lastError = errors[0] ?? null;
	} catch (error) {
		linkSession.lastError = _message(error);
	} finally {
		if (session === _sessionEpoch) _holding = false;
	}
}

// ------------------------------------------------------------------ roles

/**
 * Place the session bar on `deck`'s bar 1 at a schedulable time (one Link beat request).
 * It forces when the deck's BEATS are out of phase with the session; with `forceForBar` a
 * whole-beat bar offset alone forces too. Returns whether it forced, or null (sending
 * nothing) when the deck is off its grid or the clock is not measured yet.
 */
async function _anchorSessionBar(deck: DeckId, forceForBar: boolean): Promise<boolean | null> {
	if (_engine === null || _timeline === null) return null;
	const audioNow = _engine.contextNow();
	if (audioNow === null) return null; // LINKCTX-01: not measurable yet, the next hold tries again
	const t = audioNow + 0.1;
	const position = _engine.positionSec(deck, t);
	const deckPhase = deckBarPhase(_beats(deck), position);
	const atUs = _linkUsAtAudioTime(t);
	if (deckPhase === null || atUs === null) return null;
	const sessionBeat = beatAtLinkUs(_timeline, atUs);
	const normalization = _normalization(deck, position);
	const split = splitBarError(foldedPhaseErrorBeats(deckPhase, sessionBeat, normalization));
	const force =
		Math.abs(beatsToMs(split.beatErrorBeats, _timeline.bpm * normalization)) > LOCKED_MS ||
		(forceForBar && split.barOffsetBeats !== 0);
	_selfForceAtMs = _now();
	const sessionPhase = deckPhaseInSessionBeats(deckPhase, normalization);
	const clock = await setLinkBeat(
		LINK_QUANTUM * Math.floor(sessionBeat / LINK_QUANTUM) + sessionPhase,
		atUs,
		force
	);
	if (clock.start_us !== null && clock.bpm !== null) {
		_timeline = { startUs: clock.start_us, bpm: clock.bpm };
		_timelineAtUs = clock.link_now_us;
	}
	return force;
}

/** LINK-114: the re-anchor, waited on at most HOLD_WAIT_MS. Its POST can queue in the browser
 * for a minute under load; awaited unbounded it held `_holding` and froze every hold, so the
 * mirror kept a stale `locked_deck` and bar offset. One in flight at a time, finishing on its own. */
async function _boundedReanchor(deck: DeckId): Promise<void> {
	if (_reanchorFlight === null) {
		const epoch = _sessionEpoch;
		const flight = {
			startedAtMs: _now(),
			promise: _reanchorOnMasterChange(deck)
				.catch((error: unknown) => {
					if (epoch === _sessionEpoch)
						_reportLinkFault(`Link bar re-anchor: ${_message(error)}`, 'reanchor');
				})
				.finally(() => {
					if (_reanchorFlight === flight) _reanchorFlight = null;
				})
		};
		_reanchorFlight = flight;
	}
	let timer: ReturnType<typeof setTimeout> | null = null;
	await Promise.race([
		_reanchorFlight?.promise,
		new Promise<void>((resolve) => {
			timer = setTimeout(resolve, HOLD_WAIT_MS);
		})
	]);
	if (timer !== null) clearTimeout(timer);
}

/**
 * LINK-102: re-anchor the session bar on `deck` when it is a NEW master (another deck, or
 * another track on the deck). Only when this laptop may move the session: ON AIR, where the
 * PA track is ours, forcing a bar offset too; with no peers a polite request is enough. The
 * first master a session sees is adopted (JOIN, take-over and reload own that moment), except
 * with no peers, where nobody else is on the timeline and it is anchored. Never again for the
 * same master: a re-anchor per hold would jump the session every beat.
 */
async function _reanchorOnMasterChange(deck: DeckId): Promise<void> {
	const master = { deck, stableId: deckStates[deck].stable_id };
	const previous = _anchoredMaster;
	if (previous !== null && previous.deck === master.deck && previous.stableId === master.stableId)
		return;
	const soloSession = linkSession.peers === 0;
	const firstSighting = previous === null;
	const mayMove = linkSession.role === 'on_air' || soloSession;
	if (!mayMove || (firstSighting && (!soloSession || _adoptFirstMaster))) {
		_anchoredMaster = master;
		return;
	}
	const epoch = _sessionEpoch;
	const forced = await _anchorSessionBar(deck, !soloSession);
	if (epoch !== _sessionEpoch || forced === null) return; // not measurable yet: the next hold tries again
	_anchoredMaster = master;
}

/** ON AIR (the engine already numbered the take-over): propose the master deck tempo, then force
 * the timeline ONCE so the session's bar boundaries land on the deck's bar 1. The placement stays
 * here, next to the audio clock; the decision is the engine's. */
async function _alignAsOnAir(): Promise<void> {
	linkSession.role = 'on_air';
	linkSession.roleReason = null;
	_previousSessionBpm = null;
	const deck = _masterDeck();
	if (deck === null || _engine === null || _timeline === null) return; // nothing playing: lead tempo only
	const st = deckStates[deck];
	const audioNow = _engine.contextNow();
	if (audioNow === null) {
		_reportLinkFault(
			`Took ON AIR without aligning the timeline: ${NO_AUDIO_GRAPH_REASON}`,
			'take-over-align'
		);
		return;
	}
	const t = audioNow + 0.1;
	const position = _engine.positionSec(deck, t);
	const gridBpm = gridBpmAt(_beats(deck), position);
	if (
		gridBpm === null ||
		deckBarPhase(_beats(deck), position) === null ||
		_linkUsAtAudioTime(t) === null
	) {
		_reportLinkFault(
			'Took ON AIR without aligning the timeline: the master deck is off its grid or the clock is not measured yet',
			'take-over-align'
		);
		return;
	}
	// A held deck leads with the BASE it holds, which for a FOLLOWING deck is the session tempo
	// it was locked to: the handover moves nothing. Leading with the rate it PLAYS (base x its
	// phase-hold trim) stepped the session by the trim (0.19 to 1.16 BPM live, Mon 12 Oct 2026);
	// st.pitch is the base since TEMPO-OFFSET-01, so this is belt and braces.
	const lock = _locks.get(deck);
	const leadTempo = lock === undefined ? st.pitch : lock.base;
	if (lock !== undefined) _locks.set(deck, { base: lock.base, sent: st.pitch, trim: lock.trim });
	// PLAY-29: a half- or double-time deck leads with the session tempo it already plays.
	const playedBpm = gridBpm * leadTempo;
	const leadBpm = playedBpm / linkTempoNormalization(playedBpm, _timeline.bpm);
	await _proposeTempo(leadBpm, deck);
	_proposal = { bpm: leadBpm, polls: 0 };
	// Force only when the deck's BEATS are out of phase with the session: a
	// commercial peer already on the beat is never yanked (INTEROP.md), and a
	// bar offset alone is not worth skipping the PEER's track on the PA (WP8 P1-2).
	const forced = await _anchorSessionBar(deck, false);
	if (forced === null) {
		_reportLinkFault(
			'Took ON AIR without aligning the timeline: the master deck is off its grid or the clock is not measured yet',
			'take-over-align'
		);
		return;
	}
	_anchoredMaster = { deck, stableId: st.stable_id };
}

/** Take over (ON AIR) or follow. Refused with the reason when Link is not joined. */
export async function setLinkRole(role: LinkRole): Promise<void> {
	if (_timer === null) await startLinkSession();
	_roleEpoch += 1;
	const clock = await postLinkRole(role, null);
	_tookSeq = clock.took_seq ?? null;
	_engineId = clock.engine_id ?? null;
	_laneLead = clock.lane_lead ?? null;
	if (role === 'on_air') await _alignAsOnAir();
	else {
		linkSession.role = 'following';
		linkSession.roleReason = null;
	}
}

/**
 * ON AIR: propose `bpm` as the session tempo and record it as OUR proposal, so the
 * lead logic waits for the session to report it instead of reading the change as a
 * peer's move (#6367 tempo nudge and ramp: a ramp step moves the deck and the session
 * in the same breath, instead of the session trailing by the ~2 s settle window).
 * The caller moves the deck tempo itself. Refused unless joined and ON AIR: a
 * FOLLOWING laptop never writes the session tempo (Link is last-writer-wins).
 */
export async function proposeOwnLinkTempo(bpm: number): Promise<void> {
	if (!Number.isFinite(bpm) || bpm <= 0)
		throw new RangeError(`proposeOwnLinkTempo: bpm must be > 0, got ${bpm}`);
	if (_timer === null) throw new Error('proposeOwnLinkTempo: the Link session is not running');
	if (linkSession.role !== 'on_air')
		throw new Error(
			'proposeOwnLinkTempo: only ON AIR proposes the session tempo (take over first)'
		);
	_proposal = { bpm, polls: 0 };
	await _proposeTempo(bpm, linkSession.lockedDeck);
}

// ---------------------------------------------------------- quantized play

/** PLAY-29: true when the Link session can place a bar start right now (joined, clock and timeline
 * measured, the Web Audio engine wired), so AutoPlay starts its follower through `startOnLinkBar`. */
export function linkBarStartReady(): boolean {
	return (
		_timer !== null &&
		_engine !== null &&
		_timeline !== null &&
		_offset !== null &&
		linkSession.connected &&
		!rustMode.enabled &&
		_outputStamp() !== null
	);
}

/** The checks a bar start makes before it touches anything; throws with the reason. */
function _assertBarStartable(deck: number): DeckId {
	const id = deck as DeckId;
	if (!DECK_IDS.includes(id)) throw new RangeError(`Link bar start: no deck ${deck}`);
	if (_engine === null || _timeline === null || !linkSession.connected) {
		throw new Error(
			`Quantized play needs a live Link session (${linkSession.lastError ?? 'not joined'})`
		);
	}
	if (deckStates[id].playing) throw new Error(`deck ${deck} is already playing`);
	if (_linkUsAtAudioTime(_audioNowOrThrow(_engine, 'Quantized play')) === null)
		throw new Error('Quantized play: the Link clock offset is not measured yet');
	return id;
}

/**
 * Start paused `id` so its next downbeat (bar 1) lands on the next session bar. A deck the
 * session holds (FOLLOWING, or any BEAT SYNC deck: Link holds those on the session tempo
 * even ON AIR) first takes the session tempo, folded to half or double time by Beat Sync's
 * own rule (PLAY-29); a free deck ON AIR leads with its own. Tempo and play go through
 * `dispatch` (P2-11: AutoPlay's is the performance-command queue).
 */
async function _startOnBar(
	id: DeckId,
	dispatch: LinkStartDispatch,
	stillWanted: () => boolean = () => true
): Promise<{ plan: QuantizedStart; startPerfMs: number }> {
	const epoch = _sessionEpoch;
	const st = deckStates[id];
	const beats = _beats(id);
	const cursorSec = st.position_ms / 1000;
	let ratio = st.pitch;
	if (linkSession.role === 'following' || effectiveBeatSync(st)) {
		const gridBpm = gridBpmAt(beats, cursorSec);
		if (gridBpm === null) throw new Error(`deck ${id} has no beat grid to match the session tempo`);
		if (_timeline === null) throw new Error('Link bar start: the session stopped while starting');
		const range = pitchRanges[id];
		const fold = linkFollowRatio(_timeline.bpm, gridBpm, range);
		if (fold === null) {
			throw new Error(
				`deck ${id} cannot reach the Link session tempo (${_timeline.bpm.toFixed(2)} BPM) inside its +-${range}% pitch range, at half or double time either`
			);
		}
		ratio = fold.ratio;
		await dispatch({ type: 'tempo', deck: id, ratio });
	}
	// Read the clock AFTER the tempo await, so the lead is measured from now.
	const engine = _engine;
	const timeline = _timeline;
	const offset = _offset;
	if (epoch !== _sessionEpoch || engine === null || timeline === null || offset === null)
		throw new Error('Link bar start: the session stopped while starting');
	const nowUs = _linkUsAtAudioTime(_audioNowOrThrow(engine, 'Quantized play'));
	if (nowUs === null) throw new Error('Quantized play: the Link clock offset is not measured yet');
	// LINK-108: the downbeat lands on the lane's red line, the MASTER grid's bar (a Link bar without one).
	const barPhaseBeats = phaseOf(linkLaneGrid(_now()).anchorBeat, LINK_QUANTUM);
	const plan = planQuantizedStart({
		beats,
		cursorSec,
		tempoRatio: ratio,
		timeline,
		nowLinkUs: nowUs,
		leadUs: ARM_LEAD_US + engine.transportLeadSec(id) * 1e6,
		barPhaseBeats
	});
	const at = _audioTimeAtLinkUs(plan.startLinkUs);
	if (at === null) throw new Error('Quantized play: lost the audio clock while arming');
	// LINK-115: a press cancelled while its tempo was being set never starts the deck.
	if (!stillWanted()) throw new Error('Link bar start: cancelled');
	const startPerfMs = linkUsToPerfMs(plan.startLinkUs, offset);
	linkSession.armed = {
		deck: id,
		atBeat: plan.atBeat,
		stage: 'scheduled',
		deadlineMs: armConfirmAtMs(startPerfMs, Infinity),
		reason: null
	};
	await dispatch({ type: 'play', deck: id, playing: true, start_at_context_sec: at });
	const waitMs = Math.max(0, (at - _audioNowOrThrow(engine, 'Quantized play')) * 1000);
	if (_armedTimer !== null) clearTimeout(_armedTimer);
	_armedTimer = setTimeout(() => {
		if (linkSession.armed?.deck === id) linkSession.armed = null;
	}, waitMs);
	return { plan, startPerfMs };
}

/** The panel's own bar start: tempo through the installed tempo dispatcher, play on the engine. */
function _panelStartDispatch(command: LinkStartCommand): Promise<unknown> {
	if (command.type === 'tempo') {
		if (_dispatchTempo === null) throw new Error('Link follow has no tempo dispatcher installed');
		return _dispatchTempo(command);
	} else if (command.type === 'play') {
		if (_engine === null) throw new Error('Link bar start: no engine installed');
		return _engine.play(command.deck, command.start_at_context_sec);
	}
	const _exhaustive: never = command;
	throw new Error(`Unhandled Link start command: ${JSON.stringify(_exhaustive)}`);
}

// ------------------------------------------------- bounded panel arm (LINK-115)

/** The panel arm in flight (one at a time; a newer press replaces its tracking). */
interface _PanelArm {
	token: number;
	deck: DeckId;
	/** The cursor it armed at: the deck has started once its playhead moved off it. */
	cursorSec: number;
	timer: ReturnType<typeof setTimeout> | null;
}
let _arm: _PanelArm | null = null;
/** A clock read older than this cannot place a bar start (a test seam shortens it). */
let _armClockStaleMs = ARM_CLOCK_STALE_MS;
let _armSeq = 0;
/** How often a grid wait re-checks the deck (ms). */
const ARM_GRID_POLL_MS = 100;

function _armLive(token: number): boolean {
	return _arm !== null && _arm.token === token;
}

/** Drop the arm in flight (timers, view) without starting or stopping anything. */
function _clearArm(): void {
	if (_arm?.timer != null) clearTimeout(_arm.timer);
	_arm = null;
	if (_armedTimer !== null) clearTimeout(_armedTimer);
	_armedTimer = null;
	linkSession.armed = null;
}

/** Record how an arm ended. A start that missed the bar is an error toast, so it is seen AND it
 * lands in the engine's client-error log (`lastError` alone was overwritten within one poll). */
function _noteArmEnd(
	deck: DeckId,
	outcome: LinkArmOutcome,
	reason: string | null,
	report: boolean
): void {
	linkSession.lastArm = { deck, outcome, reason, at: new Date().toISOString() };
	if (report && reason !== null) {
		pushToast(
			armPlayedNowText(deck, reason),
			'error',
			8_000,
			undefined,
			{ source: 'link-quantized-play', deck, outcome },
			`link-arm-${deck}`
		);
	}
}

/** Why the session cannot place a bar start right now, or null when it can. */
function _armRefusal(): string | null {
	if (_engine === null || _timeline === null || !linkSession.connected)
		return `the Link session is not live (${linkSession.lastError ?? 'not joined'})`;
	if (rustMode.enabled) return 'Link bar starts need the Web Audio engine';
	const clock = armClockRefusal(_clockOkAtMs, _now(), _armClockStaleMs);
	if (clock !== null) return `Link clock not moving (${clock})`;
	const audioNow = _engine.contextNow();
	if (audioNow === null) return NO_AUDIO_GRAPH_REASON;
	if (_linkUsAtAudioTime(audioNow) === null) return 'the Link clock offset is not measured yet';
	return null;
}

/** A grid a bar start can use: a tempo at the cursor and a downbeat after it. */
function _deckGridReady(deck: DeckId): boolean {
	const beats = _beats(deck);
	const cursorSec = deckStates[deck].position_ms / 1000;
	return gridBpmAt(beats, cursorSec) !== null && nextDownbeatSec(beats, cursorSec) !== null;
}

function _sleep(ms: number): Promise<void> {
	return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Resolve `promise`, or null once page time reaches `deadlineMs`. A late rejection is logged. */
async function _beforeDeadline<T>(promise: Promise<T>, deadlineMs: number): Promise<T | null> {
	let timer: ReturnType<typeof setTimeout> | null = null;
	const late = new Promise<null>((resolve) => {
		timer = setTimeout(() => resolve(null), Math.max(0, deadlineMs - _now()));
	});
	promise.catch((error: unknown) =>
		console.warn(`[link] bar start settled after its deadline: ${_message(error)}`)
	);
	try {
		return await Promise.race([promise, late]);
	} finally {
		if (timer !== null) clearTimeout(timer);
	}
}

/** Play the armed deck now (a scheduled start that never ran is stopped first), and record why. */
async function _armPlayNow(token: number, reason: string, report = true): Promise<void> {
	if (!_armLive(token)) return;
	const deck = (_arm as _PanelArm).deck;
	_clearArm();
	const engine = _engine;
	try {
		if (engine === null) throw new Error('no engine installed');
		if (deckStates[deck].playing) await engine.pause(deck);
		await engine.play(deck, _audioNowOrThrow(engine, 'Play now'));
		_noteArmEnd(deck, 'played_now', reason, report);
	} catch (error) {
		_noteArmEnd(deck, 'failed', `${reason}; playing now failed too: ${_message(error)}`, true);
	}
}

/** At the confirm instant: the deck is moving (on the bar), or it plays now with the reason. */
function _confirmArm(token: number): void {
	if (!_armLive(token) || _engine === null) return;
	const arm = _arm as _PanelArm;
	const audioNow = _engine.contextNow();
	const started =
		audioNow !== null &&
		armDeckStarted({
			playing: deckStates[arm.deck].playing,
			armedCursorSec: arm.cursorSec,
			positionNowSec: _engine.positionSec(arm.deck, audioNow)
		});
	if (started) {
		_clearArm();
		_noteArmEnd(arm.deck, 'on_bar', null, false);
		return;
	}
	void _armPlayNow(
		token,
		'it had not started by its Link bar (audio clock not moving), played now'
	);
}

async function _runArm(id: DeckId, token: number, pressMs: number): Promise<void> {
	const refusal = _armRefusal();
	if (refusal !== null) return _armPlayNow(token, `${refusal}, played now`);
	const bpm = (_timeline as LinkTimeline).bpm;
	const deadlineMs = pressMs + armBoundMs(bpm, LINK_QUANTUM);
	if (!_deckGridReady(id)) {
		// GRIDFALL (#6494): a missing grid is generated, not played around; wait one bar for it.
		linkSession.armed = {
			deck: id,
			atBeat: null,
			stage: 'waiting_grid',
			deadlineMs,
			reason: "waiting for this track's beat grid"
		};
		(_engine as LinkSessionEngine).requestBeatGrid(id);
		const gridUntilMs = pressMs + armGridWaitMs(bpm, LINK_QUANTUM);
		while (_armLive(token) && !_deckGridReady(id) && _now() < gridUntilMs)
			await _sleep(ARM_GRID_POLL_MS);
		if (!_armLive(token)) return;
		if (!_deckGridReady(id)) return _armPlayNow(token, 'no beat grid yet, played unsynced');
		const late = _armRefusal();
		if (late !== null) return _armPlayNow(token, `${late}, played now`);
	}
	linkSession.armed = { deck: id, atBeat: null, stage: 'scheduling', deadlineMs, reason: null };
	const placed = await _beforeDeadline(
		_startOnBar(id, _panelStartDispatch, () => _armLive(token)),
		deadlineMs
	);
	if (!_armLive(token)) return;
	if (placed === null)
		return _armPlayNow(
			token,
			'placing the start on the Link bar did not finish in time, played now'
		);
	if (_armedTimer !== null) clearTimeout(_armedTimer);
	_armedTimer = null;
	linkSession.armed = {
		deck: id,
		atBeat: placed.plan.atBeat,
		stage: 'scheduled',
		deadlineMs,
		reason: null
	};
	const confirmAtMs = armConfirmAtMs(placed.startPerfMs, deadlineMs);
	(_arm as _PanelArm).timer = setTimeout(
		() => _confirmArm(token),
		Math.max(0, confirmAtMs - _now())
	);
}

/**
 * LINK-22/115: start paused `deck` so its next downbeat (bar 1) lands on the next session bar,
 * bounded: it starts on the bar, or by `armBoundMs` it plays now with a visible, recorded reason
 * (no grid yet after one bar, a refusal, a clock that is not moving). Throws only for a press that
 * cannot be a play at all (no such deck, already playing, no Link page wiring).
 */
export function armQuantizedPlay(deck: number): void {
	const id = deck as DeckId;
	if (!DECK_IDS.includes(id)) throw new RangeError(`Link bar start: no deck ${deck}`);
	if (deckStates[id].playing) throw new Error(`deck ${deck} is already playing`);
	if (_engine === null)
		throw new Error('Quantized play needs a live Link session (no engine installed)');
	_clearArm();
	const token = ++_armSeq;
	_arm = { token, deck: id, cursorSec: deckStates[id].position_ms / 1000, timer: null };
	void _runArm(id, token, _now()).catch((error: unknown) =>
		_armPlayNow(token, `Link could not place the start (${_message(error)}), played now`)
	);
}

/** LINK-115: an armed deck's Shift+click: drop the bar start and play now (the DJ's choice, no toast). */
export function playArmedNow(deck: number): void {
	if (_arm === null || _arm.deck !== deck)
		throw new Error(`deck ${deck} has no quantized play armed`);
	void _armPlayNow(_arm.token, 'Shift+click, played now', false);
}

/** LINK-115: what an agent reads about the arm in flight and the last one (the mirror carries the same). */
export function linkArmState(): {
	armed: typeof linkSession.armed;
	last: typeof linkSession.lastArm;
	now_ms: number;
} {
	return { armed: linkSession.armed, last: linkSession.lastArm, now_ms: _now() };
}

/**
 * PLAY-29: the same bar start, awaited, for AutoPlay: it resolves once the start is scheduled
 * (the deck reads playing, audible at the planned bar) and rejects with the reason; AutoPlay
 * then falls back to its plain play (PLAY-27), so a start Link cannot place never goes silent.
 * Tempo and play go through `dispatch` (P2-11: the performance-command queue).
 */
export async function startOnLinkBar(
	deck: number,
	dispatch: LinkStartDispatch
): Promise<QuantizedStart> {
	const id = _assertBarStartable(deck);
	try {
		return (await _startOnBar(id, dispatch)).plan;
	} catch (error) {
		if (linkSession.armed?.deck === id) linkSession.armed = null;
		throw error;
	}
}

export function cancelQuantizedPlay(deck: number): void {
	if (linkSession.armed?.deck !== deck) return;
	const panel = _arm !== null && _arm.deck === deck;
	_clearArm();
	if (panel) _noteArmEnd(deck as DeckId, 'cancelled', null, false);
	void _engine?.pause(deck as DeckId).catch((error: unknown) => {
		_reportLinkFault(
			`deck ${deck}: cancelling the Link start failed: ${_message(error)}`,
			'cancel'
		);
	});
}

/** A Link fault from work nobody awaits: shown in `lastError` AND as an error toast, so the
 * engine's client-error log has it (the next poll overwrites `lastError` within 250 ms). */
function _reportLinkFault(message: string, kind: string): void {
	linkSession.lastError = message;
	pushToast(
		message,
		'error',
		8_000,
		undefined,
		{ source: `link-session-${kind}` },
		`link-fault-${kind}`
	);
}

// --------------------------------------------------------------- lifecycle

/** B2B on (the panel or `setLinkRole`): needs LINK joined; warms the clock, then polls.
 * While it runs, link-tempo's tempo-only poll stands down (`linkSessionOwnsTempo`). */
export async function startLinkSession(): Promise<void> {
	stopLinkSession();
	try {
		if (!(await getLinkClock()).enabled) throw new Error('Link is not joined: press LINK first');
	} catch (error) {
		// 503 means joined but Carabiner silent (or still connecting): the poll reports it.
		if (!(error instanceof ApiError && error.status === 503)) throw error;
	}
	await _beginSession();
}

/**
 * LINK-100: a page reload re-attaches the B2B session the engine still has. Called by
 * link-tempo's engine watch when the engine reads joined and this page runs nothing yet.
 * The engine's role is adopted as is (ON AIR stays ON AIR, FOLLOWING stays FOLLOWING),
 * then the same warm-up and poll a JOIN starts arm the holds. Nothing is written to the
 * engine: no LINK enable (which could re-seed the tempo), no role post, no timeline force,
 * no take-over stamp (this page did not take the turn). True when it re-attached; false
 * when the engine is not joined or a JOIN/LEAVE on this page overtook the read. A 503
 * (Carabiner silent, role unknown) throws, and the next watch tick tries again.
 */
export async function resumeLinkSession(): Promise<boolean> {
	if (_timer !== null) return false;
	stopLinkSession();
	const epoch = _sessionEpoch;
	const clock = await getLinkClock();
	if (epoch !== _sessionEpoch || _timer !== null || !clock.enabled) return false;
	_adoptFirstMaster = true;
	linkSession.role = clock.role;
	linkSession.roleReason = null;
	await _beginSession();
	return true;
}

async function _beginSession(): Promise<void> {
	const epoch = _sessionEpoch;
	// B2BSLO-05: record from the first moment of the session, warm-up included, so an audible gap
	// while the clock warms up is kept (unstamped until the first ping) instead of never heard.
	startLinkContinuity({
		linkNowUs,
		sessionBeatAt: (us) => (_timeline === null ? null : beatAtLinkUs(_timeline, us))
	});
	_startBoothWhenOn(epoch).catch((error: unknown) =>
		console.error('[link] the shared booth wiring failed to start', error)
	);
	try {
		for (let i = 0; i < WARMUP_PINGS; i += 1) {
			const sentMs = _now();
			const { link_now_us } = await pingLinkClock();
			if (epoch !== _sessionEpoch) return; // stopped (LEAVE) or restarted while warming up
			_recordPing(sentMs, _now(), link_now_us);
		}
	} catch (error) {
		if (epoch === _sessionEpoch) stopLinkContinuity(); // the session never started
		throw error;
	}
	_timer = setInterval(() => {
		if (!_pollTimerPausedForTests) void _poll();
	}, POLL_MS);
	_unsubscribeLinkPush = [
		subscribe(TOPIC_LINK_CHANGED, _requestPoll),
		subscribeResync(_requestPoll)
	];
	_holdTimer = setInterval(() => {
		if (_polling && _now() - _lastHoldTickMs >= POLL_MS) void _holdTick();
	}, POLL_MS);
	setLinkBeatSyncOwner(() => !rustMode.enabled); // the Rust engine is not held (see _poll)
	await _poll();
}

/** B2BBOOTH-31/38: the booth loads only when the engine answers GET /booth (flag on); a 403 is the
 * flag off and loads nothing. The wire itself loads the mirror once the booth goes live. */
async function _startBoothWhenOn(epoch: number): Promise<void> {
	const response = await fetch(`${API_BASE}/api/v1/b2b/booth`, { cache: 'no-store' });
	if (response.status === 403) {
		// the shared booth (or Link) flag is off on this engine: the booth UI shows its reason (B2BBOOTH-50)
		const reason = boothOffReason(await response.json().catch(() => null), 403);
		if (epoch === _sessionEpoch) boothUi.probe = { kind: 'off', reason };
		return;
	}
	if (!response.ok) {
		if (epoch === _sessionEpoch)
			boothUi.probe = {
				kind: 'error',
				reason: `GET /api/v1/b2b/booth answered ${response.status}`
			};
		throw new Error(`GET /api/v1/b2b/booth answered ${response.status}`);
	}
	const wire = await import('./booth/booth-wire.svelte');
	if (epoch !== _sessionEpoch || _boothWire !== null) return; // stopped or restarted meanwhile
	_boothWire = wire.startBoothWire({ linkNowUs });
	// S6: the booth UI reads the page's store (the singleton the wire just created).
	const { boothStore } = await import('./booth/booth.svelte');
	if (epoch !== _sessionEpoch) return;
	boothUi.store = boothStore();
	boothUi.probe = { kind: 'on' };
}

export function stopLinkSession(): void {
	_boothWire?.stop();
	_boothWire = null;
	boothUi.store = null;
	boothUi.probe = { kind: 'unknown' };
	stopLinkContinuity();
	for (const unsubscribe of _unsubscribeLinkPush) unsubscribe();
	_unsubscribeLinkPush = [];
	_pollAgain = false;
	_pollTimerPausedForTests = false;
	if (_timer !== null) clearInterval(_timer);
	if (_holdTimer !== null) clearInterval(_holdTimer);
	_holdTimer = null;
	_clockOkAtMs = null;
	_lastHoldTickMs = -Infinity;
	if (_arm !== null) {
		const deck = _arm.deck;
		_clearArm();
		_noteArmEnd(deck, 'cancelled', 'the Link session stopped', false);
	}
	if (_armedTimer !== null) clearTimeout(_armedTimer);
	_timer = null;
	setLinkBeatSyncOwner(null);
	_armedTimer = null;
	_pings = [];
	_offset = null;
	_timeline = null;
	_timelineAtUs = null;
	for (const deck of [..._locks.keys()]) _retireLock(deck);
	_heldOffsets.clear();
	_barPlaced.clear();
	_lastBarPlacement = null;
	_reanchorFlight = null;
	_inFlight.clear();
	_maxHoldMs.clear();
	_lastHoldStartMs.clear();
	_holdErrors = [];
	_sessionEpoch += 1;
	_polling = false;
	_holding = false;
	_previousSessionBpm = null;
	_proposal = null;
	_anchoredMaster = null;
	_adoptFirstMaster = false;
	_tookSeq = null;
	_engineId = null;
	Object.assign(linkSession, {
		enabled: false,
		connected: false,
		peers: 0,
		bpm: null,
		beat: null,
		phase: null,
		lockState: 'off',
		phaseErrorMs: null,
		barOffsetBeats: null,
		rangeNote: null,
		offsetMs: null,
		offsetJitterMs: null,
		rttMs: null,
		armed: null,
		clockIssue: null,
		lockedDeck: null,
		followers: {}
	});
}

/** Test seam: how old a clock read may be before an arm reads the Link clock as not moving. */
export function _setArmClockStaleMsForTests(ms: number): void {
	_armClockStaleMs = ms;
}

/** Test seam: how long a clock read may be late before it reads as not answering. */
export function _setLinkClockSilentMsForTests(ms: number): void {
	_clockSilentMs = ms;
}

/** LINK-54: link-tempo's engine watch reports LINK state here; kept only while B2B is not running
 * (the 4 Hz session poll is the truth then). Never starts the session itself: the watch calls
 * `resumeLinkSession` for that (LINK-100). */
export function noteEngineLink(status: {
	enabled: boolean;
	connected: boolean;
	peers: number | null;
}): void {
	linkSession.engineLink =
		_timer === null
			? { enabled: status.enabled, connected: status.connected, peers: status.peers }
			: null;
}

/** Test seam: stop (false) or resume (true) the 4 Hz poll timer, so only a push reads the clock. */
export function _setLinkPollTimerForTests(running: boolean): void {
	_pollTimerPausedForTests = !running;
}

/** Test seam: one poll, as the timer runs it. */
export async function _pollLinkSessionForTests(): Promise<void> {
	await _poll();
}
