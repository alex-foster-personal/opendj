/**
 * /performance auto-play controller (v1 hard-cut).
 *
 * When prefs.auto_play_enabled: as the MASTER deck (never a non-master playing
 * deck - see pickSourceDeck) enters the remaining-time window, load the next
 * playlist track onto a free or stopped follower and start it via
 * performance-ipc. Default pick: earliest un-played membership row with
 * Camelot key +-1 and BPM inside Beat Sync pitch bounds (optional
 * maximize-reach / Warnsdorff slack). Optional enforce_play_order walks strict
 * playlist order after current.
 *
 * The full scenario matrix this controller implements lives at the top of
 * auto-play.ts. Read it before changing anything here.
 *
 * Beat Sync is requested only when a real BAR/BEAT phase-lock plan succeeds;
 * otherwise follower Beat Sync is explicitly disabled and play continues
 * free-tempo (see .planning/beat-sync-phase-lock-explainer-SA.md).
 *
 * Failed handoffs quarantine the candidate and re-arm (bounded) so ghost
 * tracks / mapping 404s cannot permanently disarm AutoPlay for the source -
 * but ONLY while nothing has landed on the follower deck (matrix rows 16/17).
 */
import { untrack } from 'svelte';
import {
	DECK_IDS,
	deckAudioClockPositionMs,
	deckStates,
	pitchRanges
} from '$lib/rb/audio-engine.svelte';
import {
	AUTO_PLAY_EMPTY_CANDIDATE_FEED_TOAST,
	AUTO_PLAY_THRESHOLD_MS,
	decideMasterPromotion,
	effectiveAutoPlayThresholdMs,
	handoffFailureIsRetryable,
	getAutoPlayFeedEpoch,
	getAutoPlayPlaylist,
	rememberAutoPlayHandoffCaps,
	registerAutoPlayFeedEpochCleanup,
	registerAutoPlayRankProvider,
	remainingAutoPlayCandidates,
	pickFollowerDeck,
	pickNextStableId,
	pickSourceDeck,
	remainingMs,
	shouldTriggerAutoPlay,
	tempoBoundsFromPitchRange,
	nextFollowerUnloadStreak,
	type AutoPlayDeckSnap,
	type AutoPlayHandoffPhase,
	type AutoPlayMasterPromotion,
	type FollowerUnloadStreak,
	autoPlayEnforcesOrder,
	clearAutoPlaySetSource
} from '$lib/rb/auto-play';
import {
	clearChartedAutoPlayOrder,
	deckSongIdentities,
	refreshChartedAutoPlayOrder
} from '$lib/rb/auto-play-chart-order';
import {
	isAutoPlayArmedEmptyActive,
	noteAutoPlayArmedEmptyOnEnable,
	noteAutoPlayPlaybackStarted,
	trackAutoPlayIdleClock,
	readAutoPlayIdleSinceMs,
	resetAutoPlayIdleClock,
	shouldRaiseAutoPlayNoMasterStall,
	shouldRaiseAutoPlaySilentStall
} from '$lib/rb/autoplay-idle';
import {
	isSilenceRecovering,
	pickPausedMasterSource,
	noteAutoPlayFollowerPlayDispatched,
	resetAutoPlaySilenceRecovery,
	resolveAutoPlaySourceForTick
} from '$lib/rb/autoplay-silence-recover';
import { clearEngineRecoveryStop, engineRecoveryStopReason } from '$lib/rb/engine-recovery-stop';
import {
	dispatchPerformanceCommand,
	performanceContextTimeNowSec,
	performanceForgetStep,
	performancePositionAnchor
} from '$lib/rb/performance-ipc.svelte';
import { mixerState } from '$lib/rb/audio-engine.svelte';
import {
	buildAutoPlayCrossfadeSchedule,
	buildAutoPlayTimedFadeSchedule,
	createAutoPlayCrossfadeDispatcher,
	type AutoPlayCrossfadeCommand
} from '$lib/rb/auto-play-crossfade';
import { autoPlayMixTrackInput } from '$lib/rb/auto-play-next';
import { pickAutoPlayMixPair } from '$lib/rb/auto-play-windows';
import { uiPrefs } from '$lib/rb/prefs.svelte';
import { pushToast } from '$lib/stores.svelte';
import {
	activateAutoPlayQueue,
	autoPlayOrder,
	clearAutoPlayOrder,
	clearAutoPlayQueue
} from '$lib/rb/autoplay-queue.svelte';
import { autoPlayExhaustionToast, autoPlayStallReason } from '$lib/rb/autoplay-stall';
import { applyAutoPlayBeatSyncDecision } from '$lib/rb/auto-play-phase-lock';
import {
	clearAutoPlayStall,
	noteAutoPlayExhaustion,
	noteAutoPlayHandoffStall,
	noteAutoPlayNoPlayingMaster,
	noteAutoPlaySilentIdle,
	readAutoPlayStall,
	retireAutoPlayStallIfAudible
} from '$lib/rb/autoplay-stall.svelte';
import { autoPlayDeckSnaps, autoPlayExcludeIds } from '$lib/rb/auto-play-snap';
import { AutoPlayHandoffError } from '$lib/rb/auto-play-handoff-error';
import { noteAutoPlayFallback } from '$lib/rb/autoplay-fallback-log';
import { runAutoPlayHandoff } from '$lib/rb/auto-play-handoff';
import {
	autoPlayDecisionCuedTrack,
	autoPlayDecisionLoading,
	autoPlayFallbackReason,
	cancelAutoPlayDecision,
	pollAutoPlayDecision,
	syncAutoPlayDecision
} from '$lib/rb/auto-play-early.svelte';
import { autoPlayYieldsNow, registerAutoPlayHandoffInFlight } from '$lib/rb/auto-play-plan-gate';
import type { DeckId } from '$lib/rb/deck-slots';
import { classifyAutoPlayStatus, type AutoPlayMirrorStatus } from '$lib/rb/autoplay-status';
import { autoPlayKeyShift } from '$lib/rb/auto-play-chain';
import { effectiveCamelotKey } from '$lib/player/key/camelot';

/** Master deck snap for an armed tick (`stable_id` set after null guards). */
type AutoPlaySourceSnap = AutoPlayDeckSnap & { stable_id: string };

const POLL_MS = 250;
/** Failed load/play attempts per source track before stopping. */
const MAX_HANDOFF_ATTEMPTS = 3;

let _timer: ReturnType<typeof setInterval> | null = null;
/** Teardown for the $effect.root that arms/disarms the poll. Install marker. */
let _stopArmWatcher: (() => void) | null = null;
let _inFlight = false;
let _triggeredFor: string | null = null;
let _playedIds = new Set<string>();
let _playedFeedEpoch = -1;
/** Epoch whose non-empty feed exhausted this source without committing a load. */
let _exhaustedFeedEpoch: number | null = null;
/** Inputs of the last charted-order simulation; equal key = skip the tick's simulate. */
const _chartKeyRef = { current: null as string | null };
let _unplayableIds = new Set<string>();
/**
 * Candidates that failed to LOAD for the current source, by id.
 *
 * The ids, not a count (Codex r3974580403): a failed candidate is quarantined
 * in `_unplayableIds` and therefore drops out of `remaining`, so a stall built
 * from `remaining` named the surviving INCOMPATIBLE rows as the files to check
 * while the ones that actually failed lived only in an expiring toast. It is
 * also source-scoped and feed-scoped: `_syncPlayedSet` retires it with the rest
 * of the playlist-scoped state, or a new playlist inherits the last one's
 * failures and is told its own candidates failed to load (r3974580407).
 */
let _attemptsFor: { source: string; failed_ids: string[] } = { source: '', failed_ids: [] };
/** Consecutive follower-unload failures for one source/follower pair (Sol P2, #5691). */
let _followerUnloadStreak: FollowerUnloadStreak | null = null;
/** Toast-once while waiting for a free follower (does not pin _triggeredFor). */
let _waitingFollowerFor: string | null = null;
/** Empty-feed toast epoch during playlist hydration, without consuming the source arm. */
let _waitingEmptyFeedEpoch: number | null = null;
/** IDs claimed before dispatch, never retired by a feed epoch, prevent duplicate loads. */
let _claimedIds = new Set<string>();
/** AUTOPLAY-16282: each deck's track at the last poll; undefined until AutoPlay first sees it. */
let _deckSeen: Partial<Record<DeckId, string | null>> = {};
/** Tracks a person put on a deck while AutoPlay ran (loaded with no AutoPlay claim): played next, never unloaded. */
let _personCued = new Map<DeckId, string>();

/** A deck whose track changed without an AutoPlay claim holds a person's cue; a deck seen first is a baseline. */
function _notePersonCues(): void {
	for (const id of DECK_IDS) {
		const now = deckStates[id].stable_id;
		const before = _deckSeen[id];
		_deckSeen[id] = now;
		if (before === undefined || before === now) continue;
		if (now !== null && !_claimedIds.has(now)) _personCued.set(id, now);
		else _personCued.delete(id);
	}
}

/** The person's cue on this follower, while it is still there and stopped. */
function _personCueOn(follower: DeckId, sourceStableId: string): string | null {
	const track = _personCued.get(follower) ?? null;
	const deck = deckStates[follower];
	return track !== null && deck.stable_id === track && !deck.playing && track !== sourceStableId
		? track
		: null;
}

function _forgetPersonCues(): void {
	_deckSeen = {};
	_personCued = new Map();
}
/** Deferred master promotion, retried until the follower is audible (row 18). */
let _pendingMaster: { deck: DeckId; stable_id: string } | null = null;
let _promoting = false;
/** Last pickSourceDeck id, used when every deck has stopped (issue #2153). */
let _lastSourceStableId: string | null = null;
/** PLAY-15: since when a deck has been playing with no playing master. */
let _noMasterSinceMs: number | null = null;

export { autoPlayOrder } from '$lib/rb/autoplay-queue.svelte';

export function readAutoPlayHandoffInFlight(): boolean {
	return _inFlight;
}

/** Same predicate the UI-mirror feeds as `handoff_pending` before classify (AGENT-20). */
export function readAutoPlayHandoffPending(): boolean {
	return _inFlight || _pendingMaster !== null;
}

// AGENT-29: a plan accepted while a handoff or a master promotion is loading, starting or moving a deck would share it, so the plan runner asks here.
registerAutoPlayHandoffInFlight(() => _inFlight || _promoting || autoPlayDecisionLoading());

/**
 * AGENT-20: what the UI-mirror publishes about AutoPlay. Read-only: it uses
 * the same source picks as `_tick` but never the resolver, which clears the
 * silence-recovery flag as a side effect.
 */
export function readAutoPlayMirrorStatus(): AutoPlayMirrorStatus {
	const snaps = _snaps();
	const source =
		pickSourceDeck(snaps) ?? (isSilenceRecovering() ? pickPausedMasterSource(snaps) : null);
	return classifyAutoPlayStatus({
		enabled: uiPrefs.auto_play_enabled,
		installed: _stopArmWatcher !== null,
		stall_reason: readAutoPlayStall()?.reason ?? null,
		has_source: source !== null && source.stable_id !== null,
		handoff_pending: readAutoPlayHandoffPending(),
		any_playing: snaps.some((deck) => deck.playing)
	});
}
function _clearChartedOrder(): void {
	clearChartedAutoPlayOrder(_chartKeyRef);
}

function _refreshChartedOrder(
	source: AutoPlayDeckSnap | null,
	snaps: readonly AutoPlayDeckSnap[],
	excludeIds: ReadonlySet<string>
): void {
	refreshChartedAutoPlayOrder({
		source,
		snaps,
		excludeIds,
		playedFeedEpoch: _playedFeedEpoch,
		playedIds: _playedIds,
		chartKey: _chartKeyRef,
		syncPlayedSet: _syncPlayedSet
	});
}

/**
 * Which arming this is. Bumped on every install, arm and disarm edge.
 *
 * A handoff is several awaits long and can reject after the operator toggled
 * AutoPlay off and on again, or left /performance and came back. "Is AutoPlay
 * on right now" answers yes for the REPLACEMENT session, which would let a
 * dead handoff restore its stale stall into it (Codex r3974381587), so a late
 * failure has to prove it belongs to the arming it started under.
 */
let _generation = 0;

/** Same arming, still armed, still installed. */
function _armedAt(generation: number): boolean {
	return uiPrefs.auto_play_enabled && _stopArmWatcher !== null && generation === _generation;
}

function _snaps(): AutoPlayDeckSnap[] {
	return autoPlayDeckSnaps(DECK_IDS, (id) => deckStates[id], deckAudioClockPositionMs);
}

function _syncPlayedSet(): void {
	const epoch = getAutoPlayFeedEpoch();
	if (epoch !== _playedFeedEpoch) {
		// Played history and quarantine are playlist-scoped, so a membership
		// change retires them. _claimedIds is NOT retired: a track AutoPlay
		// already put on a deck must stay unpickable regardless of the feed.
		_playedIds = new Set();
		_unplayableIds = new Set();
		_attemptsFor = { source: '', failed_ids: [] };
		_followerUnloadStreak = null;
		_playedFeedEpoch = epoch;
		if (_exhaustedFeedEpoch !== null) {
			_triggeredFor = null;
			_exhaustedFeedEpoch = null;
		}
	}
}

/**
 * Load + start the follower, then hand it the master role.
 *
 * Two phases, split at the moment the track lands on the deck (matrix rows
 * 16/17). Everything before is retryable with a different candidate; nothing
 * after is, because the operator now has a loaded deck and a second load would
 * be exactly the duplicate this module exists to prevent.
 */
function _mixTrackInput(deck: DeckId) {
	const st = deckStates[deck];
	const grid = st.anlz?.beatgrid.beats ?? [];
	return autoPlayMixTrackInput(
		grid,
		(st.duration_ms ?? 0) / 1000,
		st.anlz?.phrases ?? [],
		st.anlz?.phrases_source,
		st.anlz?.vocals ?? null
	);
}

async function _handoff(
	source: AutoPlayDeckSnap,
	follower: DeckId,
	nextId: string,
	generation: number
): Promise<void> {
	const handoffId = `autoplay:${source.stable_id}:${nextId}:${generation}`;
	const mixPair = pickAutoPlayMixPair(_mixTrackInput(source.id), _mixTrackInput(follower));
	let crossfadeRunner: ReturnType<typeof createAutoPlayCrossfadeDispatcher> | null = null;
	const outcome = await runAutoPlayHandoff(nextId, {
		stillArmed: () => _armedAt(generation),
		followerStableId: () => deckStates[follower].stable_id,
		unload: () =>
			dispatchPerformanceCommand({ type: 'unload', deck: follower }, undefined, 'autoplay-handoff'),
		load: () =>
			dispatchPerformanceCommand(
				_loadCommand(follower, nextId, _loadKeyShift(source.id, nextId)),
				undefined,
				'autoplay-handoff'
			),
		beatSync: () => applyAutoPlayBeatSyncDecision(source, follower),
		followerReadyForPlay: () => {
			const st = deckStates[follower];
			return st.stable_id === nextId && st.duration_ms !== null;
		},
		// Stems upgrade after the load resolves; the full mix plays meanwhile, so this is waited for, never a refusal.
		followerStemsSettled: () => deckStates[follower].stems.status !== 'loading',
		sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
		primeFollowerFader: () =>
			dispatchPerformanceCommand(
				{ type: 'fader', deck: follower, value: 0 },
				undefined,
				'autoplay-handoff'
			),
		buildCrossfade: (): AutoPlayCrossfadeCommand[] => {
			const srcCh = mixerState.channels[source.id];
			const folCh = mixerState.channels[follower];
			const levels = {
				handoff_id: handoffId,
				source_deck: source.id,
				follower_deck: follower,
				source_fader: srcCh.fader,
				follower_target_fader: folCh.fader > 0 ? folCh.fader : 1,
				crossfader: mixerState.crossfader,
				source_assign: srcCh.assign,
				follower_assign: folCh.assign
			};
			const beatFade = buildAutoPlayCrossfadeSchedule({
				...levels,
				mix_pair: mixPair,
				outgoing_beats: deckStates[source.id].anlz?.beatgrid.beats ?? [],
				anchor: performancePositionAnchor(source.id)
			});
			if (beatFade.length > 0) return beatFade;
			// No grid or no anchor on the outgoing deck: the same fade on the audio clock, so the primed follower is heard.
			// No clock means no audio graph, so nothing is playing to fade from.
			const nowContextSec = performanceContextTimeNowSec();
			if (!Number.isFinite(nowContextSec)) return [];
			console.info(
				`[autoplay] no beat grid on deck ${source.id}: timed fade into deck ${follower}`
			);
			noteAutoPlayFallback(
				'timed_fade',
				`no beat grid on deck ${source.id}, timed fade into deck ${follower}`
			);
			return buildAutoPlayTimedFadeSchedule({
				...levels,
				now_context_sec: nowContextSec,
				remaining_ms: remainingMs(
					deckAudioClockPositionMs(source.id),
					deckStates[source.id].duration_ms
				),
				bpm: deckStates[source.id].bpm
			});
		},
		runCrossfade: (schedule) => {
			crossfadeRunner = createAutoPlayCrossfadeDispatcher({
				dispatch: (command) => dispatchPerformanceCommand(command, undefined, 'autoplay-handoff'),
				forgetStep: performanceForgetStep,
				contextNowSec: performanceContextTimeNowSec,
				stillArmed: () => _armedAt(generation)
			});
			crossfadeRunner.start(schedule);
			return () => crossfadeRunner?.cancel();
		},
		play: () =>
			dispatchPerformanceCommand(
				{ type: 'play', deck: follower, playing: true },
				undefined,
				'autoplay-handoff'
			),
		notifySyncSkip: (message) => pushToast(message, 'info'),
		onPlayDispatched: noteAutoPlayFollowerPlayDispatched,
		notifyCleanupFailed: (message) =>
			pushToast(
				`auto-play: deck ${follower} kept ${nextId.slice(0, 12)}... after AutoPlay was switched off: ${message}`,
				'error'
			)
	});
	if (outcome === 'abandoned-disarmed') {
		console.info(
			`[autoplay] handoff abandoned: AutoPlay was switched off mid-handoff (deck ${follower}, ${nextId.slice(0, 12)})`
		);
		// Nothing was handed off, so roll back what _tick claimed for it: a quick
		// re-enable on the same source must be able to hand off again.
		_triggeredFor = null;
		_claimedIds.delete(nextId);
		_playedIds.delete(nextId);
		return;
	}
	// pickSourceDeck only ever arms off the master, so AutoPlay must move
	// master to the deck it just started - otherwise the next tick still sees
	// the (now trailing/finished) old master as source and stalls.
	//
	// Deferred, not awaited here (row 18): `play` only SCHEDULES the transport,
	// while `audible` is published later by the presented-transport
	// observation. Asking for master in this microtask therefore hit
	// "setDeckMaster: cannot select paused deck N while decks [...] are audible
	// or scheduled to play" on nearly every handoff - the outgoing master is
	// audible by definition at handoff time. _promoteMaster retries once the
	// follower is actually presenting audio.
	_pendingMaster = { deck: follower, stable_id: nextId };
}

/** Idempotent, single-shot per pending promotion; safe to call every tick. */
async function _promoteMaster(): Promise<void> {
	if (_promoting) return;
	const pending = _pendingMaster;
	if (pending === null) return;
	const snap = _snaps().find((d) => d.id === pending.deck) ?? null;
	const decision: AutoPlayMasterPromotion = decideMasterPromotion({
		pending_deck: pending.deck,
		pending_stable_id: pending.stable_id,
		deck: snap,
		audible: deckStates[pending.deck].audible
	});
	if (decision === 'wait') return;
	if (decision === 'drop') {
		_pendingMaster = null;
		resetAutoPlaySilenceRecovery();
		return;
	}
	if (decision === 'promote') {
		_pendingMaster = null;
		_promoting = true;
		const generation = _generation;
		try {
			await dispatchPerformanceCommand(
				{ type: 'master', deck: pending.deck },
				undefined,
				'autoplay-handoff'
			);
		} catch (error: unknown) {
			if (!_armedAt(generation)) return;
			const message = error instanceof Error ? error.message : String(error);
			pushToast(`auto-play: deck ${pending.deck} master handover refused: ${message}`, 'error');
			// PLAY-08 (r3974888765): playing, not master, so nothing queues
			// after it. Terminal, and it was only ever an expiring toast.
			noteAutoPlayHandoffStall('master-handover-refused', pending.stable_id, message, true);
		} finally {
			_promoting = false;
		}
		return;
	}
	const _exhaustive: never = decision;
	throw new Error(`unhandled master promotion decision: ${String(_exhaustive)}`);
}

/**
 * PLAY-15: a deck playing with no playing master leaves AutoPlay blind, since
 * pickSourceDeck only arms off the master. Say so while the music is still
 * going, not 30 s after it ends (Mon 5 Oct 2026, silver preview).
 */
function _noteNoPlayingMaster(noSource: boolean, snaps: readonly AutoPlayDeckSnap[]): void {
	const playingDeck = snaps.find((d) => d.playing && d.stable_id !== null) ?? null;
	if (!noSource || playingDeck === null || _pendingMaster !== null) {
		_noMasterSinceMs = null;
		return;
	}
	const now = Date.now();
	_noMasterSinceMs ??= now;
	if (
		shouldRaiseAutoPlayNoMasterStall({
			enabled: uiPrefs.auto_play_enabled,
			any_playing: true,
			playing_master: false,
			pending_master: false,
			stall_active: readAutoPlayStall() !== null,
			no_master_since_ms: _noMasterSinceMs,
			now_ms: now
		})
	) {
		noteAutoPlayNoPlayingMaster(playingDeck.stable_id!);
	}
}

/** A follower load, shifted when the pick fits the master's heard key only after a shift. */
function _loadCommand(deck: DeckId, stable_id: string, keyShift: number) {
	// The picker intentionally treats duplicate stable ids as one recording.
	// Use the first visible membership: an edit-only membership carries its
	// window, while source-then-edit keeps the source as the candidate.
	const row = getAutoPlayPlaylist().find((candidate) => candidate.stable_id === stable_id);
	return {
		type: 'load' as const,
		deck,
		stable_id,
		...(row?.edit_id ? { edit_id: row.edit_id } : {}),
		...(row?.in_ms != null ? { in_ms: row.in_ms } : {}),
		...(row?.out_ms != null ? { out_ms: row.out_ms } : {}),
		...(keyShift !== 0 ? { key_shift: keyShift } : {})
	};
}

/** AUTOPLAY-HEARD: the key and tempo the master is heard at: its own key plus the applied shift, its BPM times its pitch. */
function _heardMaster(deck: DeckId): { key: string | null; bpm: number | null } {
	const state = deckStates[deck];
	const pitch = state.pitch > 0 ? state.pitch : 1;
	return {
		key: effectiveCamelotKey(state.key, state.key_shift_semitones),
		bpm: state.bpm === null ? null : state.bpm * pitch
	};
}

/** AUTOPLAY-HEARD: the shift a follower load applies so `track` fits the master's heard key, within the user's max (0 when none fits or a key is unknown). */
function _loadKeyShift(sourceDeck: DeckId, track: string): number {
	const row = getAutoPlayPlaylist().find((r) => r.stable_id === track);
	if (row === undefined) return 0;
	return (
		autoPlayKeyShift(
			row.key,
			_heardMaster(sourceDeck).key,
			uiPrefs.compatible_filter.key_shift_max
		) ?? 0
	);
}

/** The next track for this master by AutoPlay's rules: key and tempo AS HEARD, played set, order, reach. */
function _pickNext(
	source: AutoPlayDeckSnap,
	follower: DeckId,
	excludeIds: ReadonlySet<string>
): string | null {
	const personCue = _personCueOn(follower, source.stable_id!);
	if (personCue !== null) return personCue;
	const bounds = tempoBoundsFromPitchRange(pitchRanges[follower]);
	const heard = _heardMaster(source.id);
	return pickNextStableId({
		playlist: getAutoPlayPlaylist(),
		current_stable_id: source.stable_id!,
		current_key: heard.key,
		current_bpm: heard.bpm,
		key_shift_max: uiPrefs.compatible_filter.key_shift_max,
		exclude_ids: excludeIds,
		played_ids: _playedIds,
		enforce_play_order: autoPlayEnforcesOrder(uiPrefs),
		min_tempo_ratio: bounds.min,
		max_tempo_ratio: bounds.max,
		maximize_reach: !autoPlayEnforcesOrder(uiPrefs) && uiPrefs.auto_play_maximize_reach,
		exclude_identities: deckSongIdentities(),
		prefer_beatgrid: uiPrefs.beat_sync_max
	});
}

/** AUTOPLAN-01: true while a decision holds the follower. */
function _pollEarlyDecision(
	source: AutoPlayDeckSnap,
	snaps: readonly AutoPlayDeckSnap[],
	excludeIds: ReadonlySet<string>
): boolean {
	const generation = _generation;
	const follower = pickFollowerDeck(snaps, source.id, uiPrefs.auto_play_two_deck);
	return pollAutoPlayDecision({
		source: {
			deck: source.id,
			stable_id: source.stable_id!,
			position_ms: source.position_ms,
			duration_ms: source.duration_ms,
			playing: source.playing,
			bpm: deckStates[source.id].bpm
		},
		follower,
		pick: (taken) =>
			follower === null ? null : _pickNext(source, follower, new Set([...excludeIds, ...taken])),
		keyShiftFor: (track) => _loadKeyShift(source.id, track),
		claim: (sourceId, track) => {
			_claimedIds.add(track);
			_playedIds.add(sourceId);
			_playedIds.add(track);
		},
		release: (track) => {
			_claimedIds.delete(track);
			_playedIds.delete(track);
		},
		stillArmed: () => _armedAt(generation)
	});
}

/** Record armed-empty, playback-started, and idle-clock signals for this poll. */
function _trackTickLiveness(snaps: readonly AutoPlayDeckSnap[], anyPlaying: boolean): void {
	noteAutoPlayArmedEmptyOnEnable({
		enabled: uiPrefs.auto_play_enabled,
		any_playing: anyPlaying,
		now_ms: Date.now()
	});
	if (anyPlaying) {
		noteAutoPlayPlaybackStarted();
		// Bug #58: a deck playing again ends any engine-recovery stop.
		clearEngineRecoveryStop();
	}
	// PLAY-18: idle only advances the stall clock. It never writes the
	// operator's toggle; the mirror says armed=false, no-deck-playing.
	trackAutoPlayIdleClock({
		enabled: uiPrefs.auto_play_enabled,
		snaps,
		pending_master: _pendingMaster !== null,
		silence_recovering: isSilenceRecovering(),
		engine_recovery_stop: engineRecoveryStopReason(),
		now_ms: Date.now()
	});
}

/** Raise a silent-idle stall when the armed-empty clock says it is due. */
function _raiseSilentStallIfDue(snaps: readonly AutoPlayDeckSnap[], anyPlaying: boolean): void {
	const sourceStableId =
		_lastSourceStableId ?? snaps.find((d) => d.stable_id !== null)?.stable_id ?? null;
	if (
		shouldRaiseAutoPlaySilentStall({
			enabled: uiPrefs.auto_play_enabled,
			any_playing: anyPlaying,
			pending_master: _pendingMaster !== null,
			silence_recovering: isSilenceRecovering(),
			engine_recovery_stop: engineRecoveryStopReason(),
			stall_active: readAutoPlayStall() !== null,
			idle_since_ms: readAutoPlayIdleSinceMs(),
			now_ms: Date.now(),
			source_stable_id: sourceStableId,
			armed_empty_active: isAutoPlayArmedEmptyActive()
		})
	) {
		noteAutoPlaySilentIdle({ source_stable_id: sourceStableId!, blocked: [] });
	}
}

/** Resolve the master source for this tick and refresh no-master stall state. */
function _resolveTickSource(snaps: readonly AutoPlayDeckSnap[]): {
	source: AutoPlayDeckSnap | null;
	remainingOverride: number | null;
} {
	const resolved = resolveAutoPlaySourceForTick(snaps, pickSourceDeck);
	const source = resolved.source;
	if (source !== null && source.stable_id !== null) {
		_lastSourceStableId = source.stable_id;
	}
	_noteNoPlayingMaster(source === null || source.stable_id === null, snaps);
	return resolved;
}

/** Sync played set, chart order, and optional early-decision hold for this source. */
function _settleTickFeed(
	source: AutoPlaySourceSnap,
	snaps: readonly AutoPlayDeckSnap[]
): { excludeIds: ReadonlySet<string>; earlyHeld: boolean } {
	_syncPlayedSet();
	retireAutoPlayStallIfAudible(source.stable_id, deckStates[source.id].audible);
	const excludeIds = autoPlayExcludeIds(source.id, snaps, _claimedIds, _unplayableIds);
	_refreshChartedOrder(source, snaps, excludeIds);
	const earlyHeld =
		uiPrefs.auto_play_early_planning && _pollEarlyDecision(source, snaps, excludeIds);
	return { excludeIds, earlyHeld };
}

/** Disarm when the source seeked back outside the handoff window. */
function _disarmOutsideWindow(
	source: AutoPlaySourceSnap,
	rem: number | null,
	windowMs: number | null
): boolean {
	if (rem !== null && windowMs !== null && rem > windowMs) {
		// Seek back out of the window: allow a later re-arm for same track.
		if (_triggeredFor === source.stable_id) _triggeredFor = null;
		if (_triggeredFor === null) _exhaustedFeedEpoch = null;
		if (_waitingFollowerFor === source.stable_id) _waitingFollowerFor = null;
		_waitingEmptyFeedEpoch = null;
		return true;
	}
	return false;
}

/** Pick a follower deck or toast once when none is free. */
function _pickFollowerOrToast(
	snaps: readonly AutoPlayDeckSnap[],
	source: AutoPlaySourceSnap
): DeckId | null {
	const follower = pickFollowerDeck(snaps, source.id, uiPrefs.auto_play_two_deck);
	if (follower === null) {
		// Do not pin _triggeredFor - retry when a deck frees; toast once.
		if (_waitingFollowerFor !== source.stable_id) {
			pushToast('auto-play: no free/stopped follower deck', 'error');
			_waitingFollowerFor = source.stable_id;
		}
		return null;
	}
	_waitingFollowerFor = null;
	return follower;
}

/** Pick the next track or report feed exhaustion without arming a handoff. */
function _resolveNextOrReportExhaustion(
	source: AutoPlaySourceSnap,
	follower: DeckId,
	excludeIds: ReadonlySet<string>
): string | null {
	const nextId = autoPlayDecisionCuedTrack(follower) ?? _pickNext(source, follower, excludeIds);
	if (nextId === null) {
		const feed = getAutoPlayPlaylist();
		const remaining = remainingAutoPlayCandidates({
			playlist: feed,
			current_stable_id: source.stable_id,
			exclude_ids: excludeIds,
			played_ids: _playedIds
		});
		const allMissing = remaining.length > 0 && remaining.every((r) => !r.file_exists);
		// An empty feed is its own diagnosis and must not be reported as a
		// key/BPM dead end: on Tue 1 Sep 2026 that message sent the maintainer reading
		// key wheels while the real fault was a feed frozen before the pane
		// had any rows. Name the actual failure so the log carries it.
		if (feed.length === 0) {
			const feedEpoch = getAutoPlayFeedEpoch();
			if (_waitingEmptyFeedEpoch !== feedEpoch) {
				pushToast(AUTO_PLAY_EMPTY_CANDIDATE_FEED_TOAST, 'info');
				_waitingEmptyFeedEpoch = feedEpoch;
			}
			// This is not a committed handoff. BrowserPanel deliberately publishes
			// [] while a playlist switch hydrates, then publishes the new rows with
			// a new epoch. Keep the source unarmed so that later feed can proceed.
			return null;
		}
		_waitingEmptyFeedEpoch = null;
		// ONE derivation for the toast and the durable state: the toast is what
		// reaches webui-client-errors-*.log, so two derivations means the
		// incident row and the screen can name different causes (r3974518065).
		const reason = autoPlayStallReason({
			all_missing: allMissing,
			load_failures: _attemptsFor.source === source.stable_id && _attemptsFor.failed_ids.length > 0,
			enforce_order: autoPlayEnforcesOrder(uiPrefs)
		});
		pushToast(autoPlayExhaustionToast(reason), 'error');
		// The tracks worth NAMING differ by cause: for a load failure they are
		// the quarantined candidates, which `remaining` has already excluded.
		const blocked =
			reason === 'candidates-failed-to-load'
				? feed.filter((row) => _attemptsFor.failed_ids.includes(row.stable_id))
				: remaining;
		// PLAY-08: the toast above expires. Issue #1640 is that nothing outlived it.
		noteAutoPlayExhaustion({ source_stable_id: source.stable_id, reason, blocked });
		_triggeredFor = source.stable_id;
		_exhaustedFeedEpoch = _playedFeedEpoch;
		return null;
	}
	return nextId;
}

/** Arm and claim the handoff candidate before dispatch (matrix row 4). */
function _claimHandoff(source: AutoPlaySourceSnap, nextId: string): number {
	// Row 4/c: arm and claim BEFORE dispatching anything. Both are one-way for
	// the life of this source track. Recording them only on success is what let
	// a late failure roll the trigger back and load a second track.
	const generation = _generation;
	_inFlight = true;
	_triggeredFor = source.stable_id;
	_exhaustedFeedEpoch = null;
	_waitingEmptyFeedEpoch = null;
	_claimedIds.add(nextId);
	_playedIds.add(source.stable_id);
	_playedIds.add(nextId);
	rememberAutoPlayHandoffCaps(nextId);
	return generation;
}

/** Run the handoff dispatch and handle retryable vs committed failures. */
async function _runHandoff(
	source: AutoPlaySourceSnap,
	follower: DeckId,
	nextId: string,
	generation: number
): Promise<void> {
	try {
		await _handoff(source, follower, nextId, generation);
		_attemptsFor = { source: '', failed_ids: [] };
		_followerUnloadStreak = null;
	} catch (error: unknown) {
		const message = error instanceof Error ? error.message : String(error);
		// NOTHING from a dead arming may report or mutate (Codex r3974734066,
		// r3974734057). The guard is here, at the top, rather than on the
		// durable raise alone: `pushToast` writes the perf ring AND posts to
		// /api/v1/client-errors, so a stale rejection was still filing a
		// server-side failure against a session that had ended; and the
		// quarantine below would make the REPLACEMENT session skip a candidate
		// it never tried, then blame it for a load failure it never had.
		//
		// Safe to abandon: every field this would have touched is module-level
		// state that teardown and the arm effect have already reset, and
		// `_inFlight` is cleared in `finally` either way.
		if (!_armedAt(generation)) return;
		// An unclassified throw is treated as committed. That is the safe
		// direction: a wrong 'load' guess would re-arm and load a second track,
		// which is the live bug. A wrong 'commit' guess only forgoes a retry.
		const phase: AutoPlayHandoffPhase =
			error instanceof AutoPlayHandoffError ? error.phase : 'commit';
		_followerUnloadStreak = nextFollowerUnloadStreak(_followerUnloadStreak, {
			phase,
			source: source.id,
			follower
		});
		if (!handoffFailureIsRetryable(phase)) {
			// Row 17: nextId IS on the follower. Do not quarantine it, do not
			// re-arm - _triggeredFor stays pinned to this source track.
			pushToast(
				`auto-play: deck ${follower} loaded ${nextId.slice(0, 12)}... but the handoff ` +
					`did not finish: ${message}`,
				'error'
			);
			noteAutoPlayFallback('handoff_failed', message);
			noteAutoPlayHandoffStall(
				'handoff-incomplete',
				source.stable_id,
				message,
				_armedAt(generation)
			);
			return;
		}
		if (phase === 'follower-unload') {
			// Sol P1 (#5648): the follower would not clear. The candidate itself is
			// fine, so it is NOT quarantined and stays pickable; only the deck is.
			_claimedIds.delete(nextId);
			_playedIds.delete(nextId);
			const count = _followerUnloadStreak?.count ?? 0;
			if (count < MAX_HANDOFF_ATTEMPTS) {
				_triggeredFor = null;
				pushToast(
					`auto-play: could not clear deck ${follower} for the next track: ${message}`,
					'info'
				);
			} else {
				pushToast(
					`auto-play stopped: deck ${follower} would not clear after ${MAX_HANDOFF_ATTEMPTS} tries: ${message}`,
					'error'
				);
				noteAutoPlayHandoffStall(
					'handoff-attempts-exhausted',
					source.stable_id,
					message,
					_armedAt(generation),
					[]
				);
			}
			return;
		}
		// Row 16: nothing landed on the deck; quarantine and try another pick.
		_unplayableIds.add(nextId);
		if (_attemptsFor.source !== source.stable_id) {
			_attemptsFor = { source: source.stable_id, failed_ids: [] };
		}
		// Distinct by construction: nextId went into _claimedIds before dispatch.
		_attemptsFor.failed_ids.push(nextId);
		if (_attemptsFor.failed_ids.length < MAX_HANDOFF_ATTEMPTS) {
			_triggeredFor = null;
			pushToast(`auto-play: skipped unplayable (${nextId.slice(0, 12)}...): ${message}`, 'info');
		} else {
			pushToast(
				`auto-play stopped after ${MAX_HANDOFF_ATTEMPTS} failed handoffs: ${message}`,
				'error'
			);
			const failed = getAutoPlayPlaylist().filter((row) =>
				_attemptsFor.failed_ids.includes(row.stable_id)
			);
			noteAutoPlayHandoffStall(
				'handoff-attempts-exhausted',
				source.stable_id,
				message,
				_armedAt(generation),
				failed
			);
		}
	} finally {
		_inFlight = false;
	}
}

async function _tick(): Promise<void> {
	if (!uiPrefs.auto_play_enabled) {
		_forgetPersonCues();
		clearAutoPlaySetSource();
		_clearChartedOrder();
		_pendingMaster = null;
		resetAutoPlayIdleClock();
		return;
	}
	_notePersonCues();
	// AUTOPLAN-04: before the yield, because the plan it follows is the one AutoPlay is yielding to.
	syncAutoPlayDecision();
	// AGENT-29: a scheduled or running agent plan owns the mix: no promotion and no handoff until it ends.
	if (autoPlayYieldsNow()) return;
	// Row 18: runs on every poll, including while a handoff is in flight.
	await _promoteMaster();
	// A plan scheduled during that await owns the mix now: checked again before any handoff is started.
	if (autoPlayYieldsNow()) return;
	if (_inFlight) return;

	const snaps = _snaps();
	const anyPlaying = snaps.some((d) => d.playing);
	_trackTickLiveness(snaps, anyPlaying);
	_raiseSilentStallIfDue(snaps, anyPlaying);

	const resolved = _resolveTickSource(snaps);
	const source = resolved.source;
	if (source === null || source.stable_id === null) {
		// Row 1, but NOT while a promotion is still settling: between the old
		// master being demoted and the new one being flagged there is a poll or
		// two with no master at all. Disarming there would let the outgoing
		// track - still inside its window - arm a second time and hand off
		// again. Only a genuine idle state clears the arm.
		if (_pendingMaster === null) {
			_triggeredFor = null;
			_exhaustedFeedEpoch = null;
			_waitingFollowerFor = null;
			_waitingEmptyFeedEpoch = null;
		}
		_clearChartedOrder();
		return;
	}
	// Guard above proves stable_id is set for the handoff path.
	const armedSource = source as AutoPlaySourceSnap;

	const settled = _settleTickFeed(armedSource, snaps);
	if (settled.earlyHeld) return;

	const rem = resolved.remainingOverride ?? remainingMs(source.position_ms, source.duration_ms);
	// min(constant, duration/2): a track shorter than the constant window must
	// not arm at t=0 (it used to load the next track over its own first beat).
	const windowMs = effectiveAutoPlayThresholdMs(source.duration_ms);
	if (_disarmOutsideWindow(armedSource, rem, windowMs)) return;

	if (
		!shouldTriggerAutoPlay({
			enabled: true,
			remaining_ms: rem,
			threshold_ms: windowMs ?? AUTO_PLAY_THRESHOLD_MS,
			source_stable_id: armedSource.stable_id,
			already_triggered_for: _triggeredFor,
			in_flight: _inFlight
		})
	) {
		return;
	}

	const follower = _pickFollowerOrToast(snaps, armedSource);
	if (follower === null) return;

	// AUTOPLAN-04: a plan owns the handoff, so reaching here means there is none, and it says why.
	console.info(`[autoplay] end-of-track handoff: ${autoPlayFallbackReason()}`);
	const nextId = _resolveNextOrReportExhaustion(armedSource, follower, settled.excludeIds);
	if (nextId === null) return;

	const generation = _claimHandoff(armedSource, nextId);
	await _runHandoff(armedSource, follower, nextId, generation);
}

function _startPoll(): void {
	if (_timer !== null) return;
	_timer = setInterval(() => {
		void _tick();
	}, POLL_MS);
}

function _stopPoll(): void {
	if (_timer === null) return;
	clearInterval(_timer);
	_timer = null;
}

/**
 * Wire the arm watcher; returns uninstall that stops it and clears all state.
 *
 * PERFMODE-04: the poll exists only while AutoPlay is ARMED. Disarmed, _tick
 * already returned before touching a deck, but the timer still woke the main
 * thread four times a second for the life of the route, which is pure burn on
 * a machine that is meant to be protecting an audio graph. The $effect makes
 * `uiPrefs.auto_play_enabled` start and stop the interval instead, so disarmed
 * costs literally nothing and arming re-creates the same 250ms poll.
 *
 * ARMED BEHAVIOR IS UNCHANGED, deliberately: the cadence, the audio-clock read
 * in _snaps and the whole handoff path are untouched, so the background-tab
 * mixing property (78d4c95b - setInterval survives a hidden tab, and _snaps
 * reads the audio clock rather than the frozen rAF mirror) still holds.
 *
 * $effect.root because this is module-level reactive state with an explicit
 * lifecycle, not a component's - the same shape as attachMidiGlue's LED root.
 */
/** Whether the performance AutoPlay controller is armed from ui prefs (issue #11216). */
export function readAutoPlayControllerArmedFromUiPrefs(): boolean {
	return uiPrefs.auto_play_enabled;
}

export function installAutoPlay(): () => void {
	if (_stopArmWatcher !== null) {
		throw new Error('auto-play already installed');
	}
	const unregisterRankProvider = registerAutoPlayRankProvider(() => autoPlayOrder.rankOf);
	const unregisterFeedEpochCleanup = registerAutoPlayFeedEpochCleanup(() => {
		void cancelAutoPlayDecision();
	});
	_stopArmWatcher = $effect.root(() => {
		$effect(() => {
			_followerUnloadStreak = null;
			_generation += 1;
			if (uiPrefs.auto_play_enabled) {
				// PLAY-05: activation creates the inspectable queue before the
				// first poll has a master track from which to calculate handoffs.
				activateAutoPlayQueue();
				_chartKeyRef.current = null;
				clearAutoPlayOrder();
				_startPoll();
			} else {
				_stopPoll();
				// PLAY-10049 (issue #3902): the poll that would have seen this off edge just stopped, so the
				// enable-edge latch and idle clock reset here; else the next enable over silent decks
				// skips armed-empty and a stale idle start raises the silent stall at once.
				resetAutoPlayIdleClock();
				_chartKeyRef.current = null;
				clearAutoPlayOrder();
				clearAutoPlayQueue();
				// AUTOPLAN-05: off means no automatic transition, unless one is already sounding.
				untrack(() => void cancelAutoPlayDecision());
				// PLAY-18: only a user turns AutoPlay off, so a stall has
				// nothing left to explain once they have.
				clearAutoPlayStall();
			}
		});
		$effect(() => {
			if (!uiPrefs.auto_play_early_planning) {
				untrack(() => void cancelAutoPlayDecision());
			}
		});
	});
	return () => {
		_generation += 1;
		unregisterFeedEpochCleanup();
		unregisterRankProvider();
		_stopArmWatcher?.();
		_stopArmWatcher = null;
		_stopPoll();
		void cancelAutoPlayDecision();
		_inFlight = false;
		_triggeredFor = null;
		_exhaustedFeedEpoch = null;
		_waitingFollowerFor = null;
		_waitingEmptyFeedEpoch = null;
		_pendingMaster = null;
		_promoting = false;
		resetAutoPlayIdleClock();
		resetAutoPlaySilenceRecovery();
		_noMasterSinceMs = null;
		_claimedIds = new Set();
		_forgetPersonCues();
		_playedIds = new Set();
		_unplayableIds = new Set();
		_attemptsFor = { source: '', failed_ids: [] };
		_followerUnloadStreak = null;
		_playedFeedEpoch = -1;
		_clearChartedOrder();
		clearAutoPlayQueue();
		clearAutoPlayStall();
	};
}
