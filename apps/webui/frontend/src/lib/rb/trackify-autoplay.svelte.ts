/**
 * Trackify unsupervised single-deck autoplay controller (PERFMODE-15).
 */
import { deckAudioClockPositionMs, deckStates, pitchRanges } from '$lib/rb/audio-engine.svelte';
import { plainLibraryFailureText } from '$lib/rb/deck-load-failure-copy';
import { currentGigRuntimeGeneration } from '$lib/rb/library-mode-runtime';
import { onSilenceDropoutStopped } from '$lib/rb/silence-dropout-act';
import { dispatchPerformanceCommand, pushToast } from '$lib/rb/performance-ipc.svelte';
import { uiPrefs } from '$lib/rb/prefs.svelte';
import {
	shouldAdvanceTrackify,
	tempoBoundsForTrackify,
	TRACKIFY_DECK_ID,
	TRACKIFY_LOAD_SKIP_DEADLINE_MS,
	type TrackifyDeckSnap
} from '$lib/rb/trackify-autoplay';
import type { AutoPlayTrackRow } from '$lib/rb/auto-play-chain';
import {
	getTrackifyFeedEpoch,
	getTrackifyFeedRows,
	noteTrackifySkipNext,
	readTrackifySkipNext
} from '$lib/rb/trackify-feed.svelte';
import {
	planTrackifyUpNext,
	shuffledTrackifyOrder,
	TRACKIFY_UP_NEXT_COUNT,
	type TrackifyPlanInput,
	type TrackifyShuffleMode
} from '$lib/rb/trackify-queue';

const POLL_MS = 250;

let _timer: ReturnType<typeof setInterval> | null = null;
let _inFlight = false;
let _triggeredFor: string | null = null;
let _playedIds = new Set<string>();
let _quarantinedIds = new Set<string>();
let _playedFeedEpoch = -1;
let _lastSkipReason: string | null = null;
let _queueHead: string | null = null;
/** PLAY-16457: the permutation shuffle mode walks, one per feed epoch. */
let _shuffleOrder: string[] = [];
/** PLAY-16457: a track a person picked to play now, until a tick acts on it. */
let _playNow: { row: AutoPlayTrackRow; back: boolean } | null = null;
/** PLAY-16457: tracks this session played, newest last, for skip back. */
let _history: string[] = [];
/** PLAY-16457: the last track played from the feed (not the queue), where in-order play resumes. */
let _contextId: string | null = null;
let _upNextSignature = '';
/** Restart the track instead of going back once it has played this long (Spotify's rule). */
const TRACKIFY_PREVIOUS_RESTART_MS = 3000;

/**
 * PLAY-16457: the reactive read model the player draws and the IPC reports:
 * the user queue, the shuffle mode, and the planned up-next list, which is
 * exactly what autoplay picks next (planTrackifyUpNext).
 */
export const trackifyQueueView = $state<{
	queue: AutoPlayTrackRow[];
	shuffle_mode: TrackifyShuffleMode;
	up_next: AutoPlayTrackRow[];
}>({ queue: [], shuffle_mode: 'smart', up_next: [] });
/**
 * The track the master silence watchdog (issue #2069) stopped on the Trackify
 * deck, until a tick acts on it. A watchdog stop is not a Pause: it lands
 * wherever the silence crossed SILENT_WHILE_PLAYING_MS, which for a track with
 * a silent outro is short of its decoded end, where `shouldAdvanceTrackify`
 * would otherwise wait forever (silver, Fri 25 Sep 2026: 49 min on 00797e57).
 */
let _dropoutStoppedId: string | null = null;
/**
 * Bumped by every install/uninstall of the controller. `_loadAndPlay`
 * captures it on entry and re-checks it after every await: a load sequence
 * still unwinding when the route tears down must retire its track (handled
 * by the `_loadGeneration` bump in `installTrackifyAutoplay`'s uninstall)
 * and must not toast or chain into another `_loadAndPlay` retry, which would
 * otherwise start a FRESH, non-superseded generation and could load/play a
 * track on the shared deck slot after this session ended -- e.g. into a Gig
 * session that has since claimed the same deck id (Sol review, PR #3676).
 */
let _installEpoch = 0;

/**
 * PERFMODE-16526b: the deck Player's AutoPlay reads and drives. Today the
 * engine's deck 1 through the performance dispatcher; Player view can install
 * another (the shared light player) without this controller changing.
 */
export interface TrackifyDeckPort {
	read(): TrackifyDeckSnap & { key: string | null; bpm: number | null };
	unload(): Promise<unknown>;
	load(stable_id: string): Promise<unknown>;
	play(): Promise<unknown>;
	restart(): Promise<unknown>;
}

export const trackifyEngineDeckPort: TrackifyDeckPort = {
	read: () => {
		const deck = deckStates[TRACKIFY_DECK_ID];
		return {
			stable_id: deck.stable_id,
			playing: deck.playing,
			position_ms: deckAudioClockPositionMs(TRACKIFY_DECK_ID),
			duration_ms: deck.duration_ms,
			key: deck.key,
			bpm: deck.bpm
		};
	},
	unload: () =>
		dispatchPerformanceCommand(
			{ type: 'unload', deck: TRACKIFY_DECK_ID },
			undefined,
			'autoplay-handoff'
		),
	load: (stable_id) =>
		dispatchPerformanceCommand(
			{
				type: 'load',
				deck: TRACKIFY_DECK_ID,
				stable_id,
				stems: false,
				suppressCommandErrorToast: true
			},
			undefined,
			'autoplay-handoff'
		),
	play: () =>
		dispatchPerformanceCommand(
			{ type: 'play', deck: TRACKIFY_DECK_ID, playing: true },
			undefined,
			'autoplay-handoff'
		),
	restart: () =>
		dispatchPerformanceCommand({
			type: 'seek',
			deck: TRACKIFY_DECK_ID,
			position_ms: 0,
			exact: true
		})
};

let _port: TrackifyDeckPort = trackifyEngineDeckPort;

function _deckSnap(): TrackifyDeckSnap {
	const { stable_id, playing, position_ms, duration_ms } = _port.read();
	return { stable_id, playing, position_ms, duration_ms };
}

function _syncEpoch(): void {
	const epoch = getTrackifyFeedEpoch();
	if (epoch !== _playedFeedEpoch) {
		_playedIds = new Set();
		_quarantinedIds = new Set();
		_triggeredFor = null;
		_playedFeedEpoch = epoch;
		_shuffleOrder = shuffledTrackifyOrder(getTrackifyFeedRows(), Math.random);
	}
}

function _planInput(feed: readonly AutoPlayTrackRow[], deck: TrackifyDeckSnap): TrackifyPlanInput {
	// Default matches the shared helper's own math at pitch=16 (%): a hardcoded
	// stand-in for "no pitch range known", made explicit via the same
	// tempoBoundsFromPitchRange formula the rest of the app uses instead of a
	// second, independently-maintained copy of it.
	const pitch = pitchRanges[TRACKIFY_DECK_ID];
	const bounds = tempoBoundsForTrackify(Number.isFinite(pitch) ? pitch : 16);
	return {
		mode: trackifyQueueView.shuffle_mode,
		feed,
		queue: trackifyQueueView.queue,
		shuffle_order: _shuffleOrder,
		played_ids: _playedIds,
		quarantined_ids: _quarantinedIds,
		current_id: deck.stable_id,
		context_id: _contextId,
		current_key: _port.read().key,
		current_bpm: _port.read().bpm,
		min_tempo_ratio: bounds.min,
		max_tempo_ratio: bounds.max,
		maximize_reach: !uiPrefs.auto_play_enforce_order && uiPrefs.auto_play_maximize_reach
	};
}

function _pickNext(feed: readonly AutoPlayTrackRow[], deck: TrackifyDeckSnap): string | null {
	return planTrackifyUpNext(_planInput(feed, deck), 1)[0]?.stable_id ?? null;
}

let _upNextTimer: ReturnType<typeof setTimeout> | null = null;

/** The poll's re-plan runs in its own task, never in the one that just loaded
 * a track: a smart-shuffle plan of 10 is tens of ms on a big feed. */
function _scheduleUpNextRefresh(): void {
	if (_upNextTimer !== null) return;
	_upNextTimer = setTimeout(() => {
		_upNextTimer = null;
		if (_timer !== null) _refreshUpNext();
	}, 0);
}

/** Re-plans the up-next list only when an input changed (one plan per track, not per tick). */
function _refreshUpNext(): void {
	const deck = _deckSnap();
	const signature = [
		getTrackifyFeedEpoch(),
		deck.stable_id,
		_playedIds.size,
		_contextId,
		_quarantinedIds.size,
		trackifyQueueView.shuffle_mode,
		_shuffleOrder.length,
		trackifyQueueView.queue.map((row) => row.stable_id).join(',')
	].join('|');
	if (signature === _upNextSignature) return;
	_upNextSignature = signature;
	trackifyQueueView.up_next = planTrackifyUpNext(
		_planInput(getTrackifyFeedRows(), deck),
		TRACKIFY_UP_NEXT_COUNT
	);
}

function _dequeue(stableId: string): void {
	const at = trackifyQueueView.queue.findIndex((row) => row.stable_id === stableId);
	if (at >= 0) trackifyQueueView.queue.splice(at, 1);
}

/**
 * Races `promise` against `TRACKIFY_LOAD_SKIP_DEADLINE_MS`. A dispatch that
 * never settles (a stalled fetch, a decode that never resolves, a queue that
 * never drains) must still surface as a load failure within the deadline so
 * `_loadAndPlay`'s existing catch block can quarantine it and move on,
 * instead of wedging `_inFlight` permanently (PERFMODE-15 P1).
 */
function _withLoadDeadline<T>(promise: Promise<T>): Promise<T> {
	return new Promise<T>((resolve, reject) => {
		const timer = setTimeout(() => {
			reject(new Error(`Trackify load did not settle within ${TRACKIFY_LOAD_SKIP_DEADLINE_MS}ms`));
		}, TRACKIFY_LOAD_SKIP_DEADLINE_MS);
		promise.then(
			(value) => {
				clearTimeout(timer);
				resolve(value);
			},
			(error: unknown) => {
				clearTimeout(timer);
				reject(error);
			}
		);
	});
}

/**
 * Generation of the one load sequence allowed to act on the Trackify deck.
 * `_withLoadDeadline` can only reject its own wrapper: the dispatcher offers
 * no cancel for a command that is already running, so a timed-out sequence
 * stays alive underneath. Every step re-checks its generation, and a sequence
 * that was superseded (by its own deadline, or by a newer load) never plays,
 * never becomes queue head, and takes back off the deck a track that its late
 * load published there.
 */
let _loadGeneration = 0;
/**
 * Settles once every dispatch of the most recent load sequence has settled.
 * The dispatcher runs one deck's commands in submission order, so a retry
 * dispatched behind a still-running timed-out load would wait for it inside
 * the dispatcher while its OWN deadline ran, and a healthy candidate would be
 * quarantined for the stale load's latency. The next sequence starts, and its
 * deadline starts, only once the deck is released.
 */
let _lastSequenceSettled: Promise<void> = Promise.resolve();

/**
 * Ceiling on how long `_lastSequenceSettled` may wait for a load sequence's
 * OWN dispatcher call, which has no cancel. `_withLoadDeadline` already
 * bounds a merely SLOW command; this bounds a command that never settles at
 * all. Without it, the raw `sequence` promise never resolves, so every later
 * `_loadAndPlay` call -- including the very retry this one triggers -- awaits
 * `_lastSequenceSettled` forever and `_inFlight` never clears (Sol review,
 * PR #3676: "do not wait forever behind a timed-out load"). Set far above
 * `TRACKIFY_LOAD_SKIP_DEADLINE_MS` so a merely-slow, still-progressing load
 * is never released early into the "nothing may reach the engine past the
 * held deck" window the existing tests already cover.
 */
const _SEQUENCE_HARD_CEILING_MS = 30_000;

function _withHardCeiling(promise: Promise<void>): Promise<void> {
	return new Promise<void>((resolve) => {
		const timer = setTimeout(() => resolve(), _SEQUENCE_HARD_CEILING_MS);
		promise.then(
			() => {
				clearTimeout(timer);
				resolve();
			},
			() => {
				clearTimeout(timer);
				resolve();
			}
		);
	});
}

/**
 * The generation of the most recent `_dispatchLoadSequence` call to have
 * STARTED submitting commands for this deck, set at the top of that
 * function -- before any of its own `await`s. A stale sequence's retirement
 * checks this immediately before its own unload dispatch (Sol review, PR
 * #3676: the dispatcher offers no cancel, so a superseded sequence's own
 * commands can still be sitting mid-queue when it finally settles late).
 * `deckStates[deck].stable_id` is checked at SUBMISSION time, not at the
 * unload's actual EXECUTION time (whenever the scheduler gets to it), so a
 * newer sequence that has ALREADY started dispatching by the time a stale
 * one retires can have its own load command queued behind, then execute,
 * AFTER the stale check passed but BEFORE the stale unload actually runs --
 * the stale unload would then run last and tear the newer, now-current
 * track back off. Once a newer generation has started dispatching, this
 * deck's single slot is that newer sequence's own load to manage (it always
 * replaces whatever was there); a superseded sequence retiring anyway would
 * only ever be racing that newer command for a queue position it cannot win
 * safely.
 */
let _lastDispatchedGeneration = -1;

async function _retireSupersededLoad(
	nextId: string,
	generation: number,
	ownRuntimeGeneration: number
): Promise<void> {
	if (generation !== _lastDispatchedGeneration) return;
	// A stale retirement must not unload once a DIFFERENT session (Gig, or a
	// remounted Trackify) has since claimed this shared deck id --
	// `currentGigRuntimeGeneration()` only changes when a session actually
	// MOUNTS and claims it (unlike `_installEpoch`, which also bumps on this
	// session's own teardown even when nobody else has claimed the deck yet,
	// a case the existing "late completion only retires the track" test
	// requires to still retire normally). Checking the shared ownership
	// generation instead of `_installEpoch` distinguishes the two (Sol review
	// round 4, PR #3676: "the retirement guard tracks only newer Trackify
	// load generations, not ownership changes to Gig or a remounted
	// session").
	if (currentGigRuntimeGeneration() !== ownRuntimeGeneration) return;
	if (_port.read().stable_id === nextId) await _port.unload();
}

async function _dispatchLoadSequence(
	nextId: string,
	generation: number,
	ownRuntimeGeneration: number
): Promise<void> {
	_lastDispatchedGeneration = generation;
	const superseded = (): boolean => generation !== _loadGeneration;
	const loaded = _port.read().stable_id;
	if (loaded !== null && loaded !== nextId) {
		await _port.unload();
		if (superseded()) return _retireSupersededLoad(nextId, generation, ownRuntimeGeneration);
	}
	if (_port.read().stable_id !== nextId) {
		await _port.load(nextId);
		if (superseded()) return _retireSupersededLoad(nextId, generation, ownRuntimeGeneration);
	}
	await _port.play();
	if (superseded()) return _retireSupersededLoad(nextId, generation, ownRuntimeGeneration);
}

async function _loadAndPlay(nextId: string, goingBack = false): Promise<void> {
	const installEpoch = _installEpoch;
	await _lastSequenceSettled;
	// `_lastSequenceSettled` can be a STALE sequence's hard ceiling, still
	// pending up to 30 s after `_loadAndPlay`'s own caller already returned
	// (its 2 s load deadline fired first). Teardown can land during that
	// wait: without this recheck, resuming here would undo teardown's own
	// invalidation and dispatch a fresh load onto a deck a later session
	// (e.g. Gig) may since have claimed (Sol review, PR #3676).
	if (_installEpoch !== installEpoch) return;
	const previousId = _port.read().stable_id;
	const generation = ++_loadGeneration;
	const sequence = _dispatchLoadSequence(nextId, generation, currentGigRuntimeGeneration());
	// A late failure of a superseded sequence is not re-reported here: its
	// track was already quarantined and toasted when the deadline fired, and
	// the dispatcher has persisted the command error on the deck itself.
	_lastSequenceSettled = _withHardCeiling(
		sequence.then(
			() => undefined,
			() => undefined
		)
	);
	try {
		await _withLoadDeadline(sequence);
		// Torn down while this sequence was in flight: `_dispatchLoadSequence`
		// already retired the track instead of playing it (its own generation
		// check went stale at teardown), so there is nothing left to publish
		// into a dead session (Sol review, PR #3676).
		if (_installEpoch !== installEpoch) return;
		_queueHead = nextId;
		const fromQueue = trackifyQueueView.queue.some((row) => row.stable_id === nextId);
		_dequeue(nextId);
		if (!fromQueue) _contextId = nextId;
		if (previousId !== null && previousId !== nextId && !goingBack) _history.push(previousId);
	} catch (error: unknown) {
		// Supersede before anything else: from here the sequence may only
		// retire its own track, never play it.
		_loadGeneration += 1;
		// Torn down while this sequence was unwinding: do not toast into a
		// dead session, and do NOT recurse into another _loadAndPlay -- that
		// would mint a fresh, non-superseded generation and could load/play a
		// track on this deck id after a later session (e.g. Gig) has claimed
		// it (Sol review, PR #3676).
		if (_installEpoch !== installEpoch) return;
		_quarantinedIds.add(nextId);
		_dequeue(nextId);
		const message = error instanceof Error ? error.message : String(error);
		_lastSkipReason = `skipped ${nextId}: ${message}`;
		pushToast(`Trackify: skipped track (${plainLibraryFailureText(message)})`, 'info');
		_triggeredFor = null;
		const feed = getTrackifyFeedRows();
		const deckSnap = _deckSnap();
		const retry = _pickNext(feed, deckSnap);
		if (retry !== null && retry !== nextId) {
			await _loadAndPlay(retry);
		}
	}
}

async function _advance(reason: 'end' | 'skip'): Promise<void> {
	const feed = getTrackifyFeedRows();
	const deck = _deckSnap();
	if (deck.stable_id !== null) _playedIds.add(deck.stable_id);
	const nextId = _pickNext(feed, deck);
	if (nextId === null) {
		_lastSkipReason = reason === 'skip' ? 'manual skip exhausted feed' : 'feed exhausted';
		if (feed.length > 0) {
			pushToast('Trackify: no more playable tracks in this feed', 'info');
		}
		// Latch on the track still loaded (unchanged by an exhausted
		// advance), not null: `shouldAdvanceTrackify` treats null as
		// "nothing triggered yet" and would fire again on the very next
		// 250 ms poll, repeating this toast indefinitely until the deck's
		// track or the feed epoch actually changes (both of which already
		// clear this latch elsewhere) (Sol review, PR #3676).
		_triggeredFor = deck.stable_id;
		_queueHead = null;
		return;
	}
	await _loadAndPlay(nextId);
}

async function _tick(): Promise<void> {
	try {
		await _tickBody();
	} finally {
		_scheduleUpNextRefresh();
	}
}

async function _tickBody(): Promise<void> {
	// PLAY-16457: a person's pick plays even with AutoPlay off.
	if (_playNow !== null && !_inFlight) {
		const ownEpoch = _installEpoch;
		const { row, back } = _playNow;
		_playNow = null;
		const current = _port.read().stable_id;
		if (current !== null) _playedIds.add(current);
		_triggeredFor = null;
		_inFlight = true;
		try {
			await _loadAndPlay(row.stable_id, back);
		} finally {
			if (_installEpoch === ownEpoch) _inFlight = false;
		}
		return;
	}
	if (!uiPrefs.auto_play_enabled) {
		// Discard rather than leave latched: readTrackifySkipNext() is
		// read-and-clear, and without this a Skip pressed while autoplay is
		// disabled sits on the latch until autoplay is re-enabled, then
		// fires against whatever track happens to be loaded at THAT later
		// moment -- not the one the operator was looking at when they
		// pressed it (Sol review, PR #3676).
		readTrackifySkipNext();
		_dropoutStoppedId = null;
		return;
	}
	_syncEpoch();
	// _inFlight MUST be checked before the skip latch is consumed. The latch
	// (readTrackifySkipNext) is read-and-clear, so if a skip lands while an
	// end-of-track advance from an earlier tick is still awaiting its
	// load/play dispatches, reading it here would start a second, concurrent
	// _advance and clear _inFlight early when that second call finishes
	// (PERFMODE-15 P1). Leaving the latch untouched while in flight re-latches
	// the request for a later tick instead of acting on it now.
	if (_inFlight) return;
	// Captured before any await: teardown resets `_inFlight` to false
	// unconditionally and bumps `_installEpoch`, but does not (and cannot)
	// cancel THIS tick's own still-awaiting `_advance`. If a new session
	// installs right after and sets `_inFlight = true` for its own advance,
	// this tick's `finally` clearing it unconditionally would clear the NEW
	// session's flag out from under it, letting a later tick of the new
	// session start a second, overlapping advance (Sol review, PR #3676).
	// Each `finally` below only clears `_inFlight` while it still owns the
	// epoch it started under.
	const ownEpoch = _installEpoch;
	if (readTrackifySkipNext()) {
		_inFlight = true;
		try {
			await _advance('skip');
		} finally {
			if (_installEpoch === ownEpoch) _inFlight = false;
		}
		return;
	}
	const deck = _deckSnap();
	const dropoutStoppedId = _dropoutStoppedId;
	_dropoutStoppedId = null;
	if (dropoutStoppedId !== null && deck.stable_id === dropoutStoppedId && !deck.playing) {
		// Marked played by _advance, like a track that ended: the watchdog
		// stopped it for silence, so it is not retried in this feed epoch.
		_lastSkipReason = `silence dropout stopped ${dropoutStoppedId}; advanced`;
		_triggeredFor = dropoutStoppedId;
		_inFlight = true;
		try {
			await _advance('end');
		} finally {
			if (_installEpoch === ownEpoch) _inFlight = false;
		}
		return;
	}
	if (deck.stable_id === null) {
		const feed = getTrackifyFeedRows();
		if (feed.length === 0) return;
		_inFlight = true;
		try {
			const first = _pickNext(feed, deck);
			if (first !== null) await _loadAndPlay(first);
		} finally {
			if (_installEpoch === ownEpoch) _inFlight = false;
		}
		return;
	}
	if (
		shouldAdvanceTrackify({
			enabled: uiPrefs.auto_play_enabled,
			deck,
			already_triggered_for: _triggeredFor,
			in_flight: _inFlight
		})
	) {
		_triggeredFor = deck.stable_id;
		_inFlight = true;
		try {
			await _advance('end');
		} finally {
			if (_installEpoch === ownEpoch) _inFlight = false;
		}
	}
}

export function readTrackifyAutoplayState(): {
	mode: 'trackify';
	autoplay_enabled: boolean;
	queue_head: string | null;
	last_skip_reason: string | null;
	deck: TrackifyDeckSnap;
	shuffle_mode: TrackifyShuffleMode;
	queue: string[];
	up_next: string[];
} {
	return {
		mode: 'trackify',
		autoplay_enabled: uiPrefs.auto_play_enabled,
		queue_head: _queueHead,
		last_skip_reason: _lastSkipReason,
		deck: _deckSnap(),
		shuffle_mode: trackifyQueueView.shuffle_mode,
		queue: trackifyQueueView.queue.map((row) => row.stable_id),
		up_next: trackifyQueueView.up_next.map((row) => row.stable_id)
	};
}

export function requestTrackifySkipNext(): void {
	noteTrackifySkipNext();
}

function _playableRow(stableId: unknown, where: string): AutoPlayTrackRow {
	if (typeof stableId !== 'string' || stableId === '') {
		throw new TypeError(`${where} expects a non-empty stable_id`);
	}
	const row = getTrackifyFeedRows().find((r) => r.stable_id === stableId);
	if (row === undefined) {
		throw new Error(`${where}: ${stableId} is not in the current feed; select its playlist first`);
	}
	if (!row.file_exists) throw new Error(`${where}: ${stableId} has no audio file on disk`);
	return row;
}

/** PLAY-16457: play this feed track next tick, replacing what plays now. */
export function requestTrackifyPlayNow(stableId: unknown): void {
	_playNow = { row: _playableRow(stableId, 'play_track'), back: false };
}

/** PLAY-16457: Spotify's skip back: restart past 3 s, else the previous track. */
export async function requestTrackifyPrevious(): Promise<'restart' | 'previous'> {
	const { position_ms: position, stable_id: loadedId } = _port.read();
	const previous = _history.at(-1);
	const loaded = loadedId !== null;
	if (previous === undefined || position > TRACKIFY_PREVIOUS_RESTART_MS) {
		if (loaded) await _port.restart();
		return 'restart';
	}
	_history.pop();
	const row = getTrackifyFeedRows().find((r) => r.stable_id === previous);
	_playNow = {
		row: row ?? {
			stable_id: previous,
			key: null,
			bpm: null,
			file_exists: true,
			title: null,
			artist: null
		},
		back: true
	};
	return 'previous';
}

/** PLAY-16457: add a feed track to the end of the user queue. */
export function enqueueTrackify(stableId: unknown): void {
	const row = _playableRow(stableId, 'queue_add');
	if (trackifyQueueView.queue.some((r) => r.stable_id === row.stable_id)) return;
	trackifyQueueView.queue.push(row);
	_refreshUpNext();
}

/** PLAY-16457: queue a row from the tracks drawer, which may browse a playlist other than the feed. */
export function enqueueTrackifyRow(row: AutoPlayTrackRow): void {
	if (typeof row?.stable_id !== 'string' || row.stable_id === '') {
		throw new TypeError('enqueueTrackifyRow expects a track row');
	}
	if (!row.file_exists) throw new Error(`${row.stable_id} has no audio file on disk`);
	if (trackifyQueueView.queue.some((r) => r.stable_id === row.stable_id)) return;
	trackifyQueueView.queue.push({ ...row });
	_refreshUpNext();
}

export function removeFromTrackifyQueue(stableId: unknown): void {
	if (typeof stableId !== 'string') throw new TypeError('queue_remove expects a stable_id');
	_dequeue(stableId);
	_refreshUpNext();
}

export function clearTrackifyQueue(): void {
	trackifyQueueView.queue.splice(0);
	_refreshUpNext();
}

export function setTrackifyShuffleMode(mode: TrackifyShuffleMode): void {
	if (mode === 'shuffle' && trackifyQueueView.shuffle_mode !== 'shuffle') {
		_shuffleOrder = shuffledTrackifyOrder(getTrackifyFeedRows(), Math.random);
	}
	trackifyQueueView.shuffle_mode = mode;
	_refreshUpNext();
}

/** Dev/e2e only: drive _loadAndPlay for failure-path acceptance (PERFMODE-15). */
export async function e2eForceTrackifyLoad(stableId: string): Promise<void> {
	if (!import.meta.env.DEV) {
		throw new Error('e2eForceTrackifyLoad is only available in dev builds');
	}
	await _loadAndPlay(stableId);
}

export function installTrackifyAutoplay(
	port: TrackifyDeckPort = trackifyEngineDeckPort
): () => void {
	if (_timer !== null) throw new Error('Trackify autoplay is already installed');
	_port = port;
	_installEpoch += 1;
	trackifyQueueView.shuffle_mode = uiPrefs.auto_play_enforce_order ? 'off' : 'smart';
	_timer = setInterval(() => {
		void _tick();
	}, POLL_MS);
	const offDropout = onSilenceDropoutStopped((decks) => {
		if (!decks.includes(TRACKIFY_DECK_ID)) return;
		_dropoutStoppedId = _port.read().stable_id;
	});
	return () => {
		offDropout();
		_dropoutStoppedId = null;
		if (_timer !== null) clearInterval(_timer);
		_timer = null;
		_inFlight = false;
		_triggeredFor = null;
		_playedIds = new Set();
		_quarantinedIds = new Set();
		_playedFeedEpoch = -1;
		_lastSkipReason = null;
		_queueHead = null;
		_shuffleOrder = [];
		_playNow = null;
		_history = [];
		_contextId = null;
		_upNextSignature = '';
		if (_upNextTimer !== null) clearTimeout(_upNextTimer);
		_upNextTimer = null;
		trackifyQueueView.queue = [];
		trackifyQueueView.up_next = [];
		// Invalidate every outstanding load sequence from this session. A
		// straggler still mid-dispatch retires its track (via the generation
		// bump) instead of publishing/playing it into whatever session -- or
		// none -- comes next, and `_loadAndPlay`'s own install-epoch check
		// stops it from toasting or retrying into a dead session (Sol review,
		// PR #3676: "invalidate outstanding load sequences during teardown").
		_installEpoch += 1;
		_loadGeneration += 1;
		_port = trackifyEngineDeckPort;
	};
}
