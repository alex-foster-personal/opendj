/**
 * Gig rescue restore orchestration: layout-only beyond 10 min, play within 10 min.
 */

import type { DeckId } from '$lib/rb/deck-id';
import {
	dispatchPerformanceCommand,
	queryPerformanceState,
	type PerformanceCommand,
	type PerformanceState
} from '$lib/rb/performance-ipc.svelte';
import { planRescueSimultaneousPlay } from '$lib/rb/performance-rescue-play';
import {
	resolveSavedOutputDevice,
	type SavedOutputDevice
} from '$lib/player/output-device-resolve';
import type { HeadphoneState } from '$lib/rb/mixer-types';
import { decodeBeatStamp } from '$lib/rb/rescue-beat-stamp';
import { parseRescueSnapshot, type RescueSnapshot } from '$lib/rb/rescue-snapshot';
import { engine } from '$lib/rb/audio-engine.svelte';
import { uiPrefs } from '$lib/rb/prefs.svelte';
import { pushToast } from '$lib/stores.svelte';
import { API_BASE } from '$lib/api';
import { performanceContextFromSearch } from '$lib/rb/app-mode';
import { mainFollowsSystemOutput } from '$lib/player/cue-native-sink';

const DECK_IDS: DeckId[] = [1, 2, 3, 4];
import { restoreStemControls } from '$lib/rb/stem-restore';
import {
	clearCleanExitStamp,
	decideLaunchRestore,
	lastExitFrom,
	readCleanExitStamp
} from '$lib/rb/launch-restore-policy';

export type RescueDeckOutcome = 'resumed' | 'paused' | 'missing';

export interface RescueRestorePlan {
	snapshot: RescueSnapshot;
	mode: 'layout' | 'play';
}

export type RescueSinkRole = 'cue' | 'master';

/** RESCUE-05, per saved sink: `none` (nothing was saved), `restored` (same id),
 * `restored_by_label` (id salted away, one output carries the saved label),
 * `not_found`, `ambiguous` (several outputs carry the label), `refused` (the
 * list or the select itself failed), `system_output` (AUDIO-DEVICE-07: the Mac
 * app's MAIN is the macOS output, so a relaunch never moves it; the operator's
 * current macOS pick wins). Only `restored` and `restored_by_label` select
 * anything. */
export type RescueSinkOutcome =
	| 'none'
	| 'system_output'
	| 'restored'
	| 'restored_by_label'
	| 'not_found'
	| 'ambiguous'
	| 'refused';

export interface RescueSinkResult {
	outcome: RescueSinkOutcome;
	/** The output this sink is routed to after the step, read back from the
	 * mixer: the restored output, or whatever the app fell back to (the
	 * enumeration policy can auto-pin a speaker as master). Null means the
	 * master follows the OS default, or no cue output is selected. */
	device_id: string | null;
	/** The warning shown to the operator; null unless the sink was not restored. */
	notice: string | null;
}

export interface RescueRestoreResult {
	snapshot_id: string;
	captured_at_ms: number;
	mode: 'layout' | 'play';
	decks: Record<string, { outcome: RescueDeckOutcome; stable_id: string | null }>;
}

/** The page's restore result: the wire shape plus the one thing only the page
 * can do, re-select the audio sinks against devices enumerated THIS launch. */
export interface RescueUiRestoreResult extends RescueRestoreResult {
	sinks: Record<RescueSinkRole, RescueSinkResult>;
}

export type RescueNotify = (message: string, kind: 'warn') => void;

export interface PerformanceRescueOptions {
	now?: () => number;
	fetch?: typeof globalThis.fetch;
	dispatch?: typeof dispatchPerformanceCommand;
	query?: typeof queryPerformanceState;
	location?: { pathname: string; search: string };
	/** Where the quit gate's clean-exit stamp lives (RESCUE-17257); localStorage by default. */
	storage?: Pick<Storage, 'getItem' | 'removeItem'>;
}

export function formatRescueAgeToast(captured_at_ms: number, nowMs: number): string {
	const ageMs = Math.max(0, nowMs - captured_at_ms);
	const hours = Math.floor(ageMs / (60 * 60 * 1000));
	if (hours >= 1) {
		return `Restored layout from ${hours} h ago`;
	}
	const minutes = Math.max(1, Math.floor(ageMs / (60 * 1000)));
	if (minutes === 1) {
		return 'Restored layout from 1 min ago';
	}
	return `Restored layout from ${minutes} min ago`;
}

function _rescueSeekMs(
	query: typeof queryPerformanceState,
	deckId: DeckId,
	snapshot: RescueSnapshot
): number {
	const deck = snapshot.decks[deckId];
	const beats =
		query().decks[deckId].beatgrid.map((beat) => ({ t: beat.time_ms / 1000 })) ?? [];
	const decoded = decodeBeatStamp(deck.beat_stamp, beats);
	if (decoded !== null) return decoded;
	return deck.cue_ms ?? deck.position_ms;
}

async function _restoreRescueDeckConfig(
	dispatch: typeof dispatchPerformanceCommand,
	query: typeof queryPerformanceState,
	deckId: DeckId,
	snapshot: RescueSnapshot
): Promise<void> {
	const deck = snapshot.decks[deckId];
	const channel = deck.mixer_channel;
	const commands: PerformanceCommand[] = [
		{ type: 'pitch_range', deck: deckId, range: deck.pitch_range },
		{ type: 'tempo', deck: deckId, ratio: deck.pitch },
		{ type: 'quantize', deck: deckId, enabled: deck.quantize_enabled },
		{ type: 'beat_sync', deck: deckId, enabled: deck.beat_sync_enabled },
		{ type: 'master_tempo', deck: deckId, enabled: deck.master_tempo_enabled },
		{
			type: 'key_sync',
			deck: deckId,
			enabled: deck.key_sync_enabled,
			...(deck.key_sync_mode === undefined ? {} : { mode: deck.key_sync_mode }),
			...(deck.key_sync_target === undefined ? {} : { target: deck.key_sync_target })
		},
		{ type: 'trim', deck: deckId, value: channel.trim },
		{ type: 'eq', deck: deckId, band: 'high', value: channel.eq_high },
		{ type: 'eq', deck: deckId, band: 'mid', value: channel.eq_mid },
		{ type: 'eq', deck: deckId, band: 'low', value: channel.eq_low },
		{ type: 'filter', deck: deckId, value: channel.filter },
		{ type: 'fader', deck: deckId, value: channel.fader },
		{ type: 'assign', deck: deckId, assign: channel.assign },
		{ type: 'channel_cue', deck: deckId, enabled: channel.cue_enabled }
	];
	for (const command of commands) {
		await dispatch(command);
	}
	await restoreStemControls(dispatch, query, deckId, deck.stems);
}

//----------------------------------------------------------------- sinks (RESCUE-05)

/** Cue first, then master: the order the snapshot has always been replayed in. */
const SINK_ROLES: readonly RescueSinkRole[] = ['cue', 'master'];
const SINK_NOUN: Readonly<Record<RescueSinkRole, string>> = {
	cue: 'cue output',
	master: 'master output'
};
/** What an unrestored sink is left with when nothing is selected for it. The
 * cue has no default device, and falling back to practice would leak PFL into
 * the room, so the cue is left unselected rather than guessed. */
const SINK_NOTHING_SELECTED: Readonly<Record<RescueSinkRole, string>> = {
	cue: 'no cue output selected (pick one in I/O)',
	master: 'using the system default output'
};
const SINK_SELECT: Readonly<
	Record<RescueSinkRole, 'headphone_output_select' | 'headphone_master_select'>
> = { cue: 'headphone_output_select', master: 'headphone_master_select' };
const NO_SINK: RescueSinkResult = { outcome: 'none', device_id: null, notice: null };

type SinkMirror = Pick<
	HeadphoneState,
	'outputs' | 'selected_output_device_id' | 'selected_master_output_device_id'
>;

function _savedSink(snapshot: RescueSnapshot, role: RescueSinkRole): SavedOutputDevice | null {
	const headphones = snapshot.mixer.headphones;
	const device_id =
		role === 'cue'
			? headphones.selected_output_device_id
			: headphones.selected_master_output_device_id;
	if (device_id === null) return null;
	// `?? null`: the label field is absent on snapshots written before RESCUE-05.
	const label =
		(role === 'cue'
			? headphones.selected_output_device_label
			: headphones.selected_master_output_device_label) ?? null;
	return { device_id, label };
}

function _selectedSinkId(headphones: SinkMirror, role: RescueSinkRole): string | null {
	return role === 'cue'
		? headphones.selected_output_device_id
		: headphones.selected_master_output_device_id;
}

/** typeof, not `!== null`: this also names a malformed (non-string) saved label. */
function _describeOutput(label: unknown, deviceId: unknown): string {
	return typeof label === 'string' && label.trim() !== ''
		? `'${label}'`
		: `(unnamed, id ${String(deviceId).slice(0, 8)})`;
}

/**
 * Report a sink the restore could not select, naming what it is ACTUALLY routed
 * to now, read back from the mixer rather than assumed: the enumeration refresh
 * can auto-pin a speaker as master (`dualSinkAssignment`), and a cue select can
 * auto-pin one too, so "the default" is only claimed when nothing is selected.
 */
function _unrestoredSink(
	role: RescueSinkRole,
	saved: SavedOutputDevice,
	outcome: 'not_found' | 'ambiguous' | 'refused',
	why: string,
	query: typeof queryPerformanceState,
	notify: RescueNotify
): RescueSinkResult {
	const headphones = query().mixer.headphones;
	const inEffect = _selectedSinkId(headphones, role);
	const fallback =
		inEffect === null
			? SINK_NOTHING_SELECTED[role]
			: `using ${_describeOutput(headphones.outputs.find((output) => output.id === inEffect)?.label, inEffect)}`;
	const notice = `Saved ${SINK_NOUN[role]} ${_describeOutput(saved.label, saved.device_id)} ${why}; ${fallback}`;
	notify(notice, 'warn');
	return { outcome, device_id: inEffect, notice };
}

function _errorText(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

async function _restoreOneSink(
	dispatch: typeof dispatchPerformanceCommand,
	query: typeof queryPerformanceState,
	role: RescueSinkRole,
	saved: SavedOutputDevice,
	notify: RescueNotify
): Promise<RescueSinkResult> {
	try {
		const resolution = resolveSavedOutputDevice(saved, query().mixer.headphones.outputs);
		if (resolution.status === 'not_found') {
			return _unrestoredSink(role, saved, 'not_found', 'not found', query, notify);
		} else if (resolution.status === 'ambiguous_label') {
			const why = `matches ${resolution.match_count} devices`;
			return _unrestoredSink(role, saved, 'ambiguous', why, query, notify);
		}
		await dispatch({ type: SINK_SELECT[role], device_id: resolution.device_id });
		return {
			outcome: resolution.status === 'matched_id' ? 'restored' : 'restored_by_label',
			device_id: resolution.device_id,
			notice: null
		};
	} catch (error) {
		// A malformed saved sink or a refused select: this sink only, never the restore.
		const why = `could not be restored: ${_errorText(error)}`;
		return _unrestoredSink(role, saved, 'refused', why, query, notify);
	}
}

/**
 * Replay the output mode, then each saved sink. A saved id is resolved against a
 * FRESH enumeration rather than handed to the selector as-is: the id was salted
 * for the crashed launch's origin, and the selector (rightly) refuses an id it
 * cannot see. A sink that cannot be restored is reported on its own and never
 * aborts the other sink or the decks (bifrost1 gate, integration-41623ef6a).
 */
async function _restoreSinks(
	dispatch: typeof dispatchPerformanceCommand,
	query: typeof queryPerformanceState,
	snapshot: RescueSnapshot,
	notify: RescueNotify,
	mainIsSystemOutput: boolean
): Promise<Record<RescueSinkRole, RescueSinkResult>> {
	await dispatch({
		type: 'output_mode',
		mode: snapshot.mixer.headphones.output_mode
	});
	const results: Record<RescueSinkRole, RescueSinkResult> = { cue: NO_SINK, master: NO_SINK };
	const savedMaster = _savedSink(snapshot, 'master');
	// AUDIO-DEVICE-07: in the Mac app a MAIN pick IS the macOS default output, so
	// replaying it would take the output away from whatever the operator chose
	// since (his headphones, Tue 3 Nov 2026: every relaunch moved it back to
	// HYPERBOOM). The output macOS plays on now is the operator's latest pick.
	if (mainIsSystemOutput && savedMaster !== null) {
		results.master = { outcome: 'system_output', device_id: null, notice: null };
	}
	const saved = { cue: _savedSink(snapshot, 'cue'), master: mainIsSystemOutput ? null : savedMaster };
	if (saved.cue === null && saved.master === null) return results;
	try {
		await dispatch({ type: 'headphone_outputs_refresh' });
	} catch (error) {
		const why = `could not be restored: ${_errorText(error)}`;
		for (const role of SINK_ROLES) {
			const sink = saved[role];
			if (sink !== null) results[role] = _unrestoredSink(role, sink, 'refused', why, query, notify);
		}
		return results;
	}
	for (const role of SINK_ROLES) {
		const sink = saved[role];
		if (sink !== null) results[role] = await _restoreOneSink(dispatch, query, role, sink, notify);
	}
	return results;
}

async function _restoreLayoutOnlyDeck(
	dispatch: typeof dispatchPerformanceCommand,
	query: typeof queryPerformanceState,
	deckId: DeckId,
	snapshot: RescueSnapshot
): Promise<'paused' | 'missing'> {
	const deck = snapshot.decks[deckId];
	const stable_id = deck.stable_id;
	if (stable_id === null || stable_id.length === 0) return 'paused';
	try {
		await dispatch({ type: 'load', deck: deckId, stable_id });
		const seekMs = _rescueSeekMs(query, deckId, snapshot);
		if (seekMs > 0) {
			await dispatch({ type: 'seek', deck: deckId, position_ms: seekMs });
		}
		await _restoreRescueDeckConfig(dispatch, query, deckId, snapshot);
		return 'paused';
	} catch {
		return 'missing';
	}
}

export async function executeRescueRestore(
	plan: RescueRestorePlan,
	opts: {
		dispatch?: typeof dispatchPerformanceCommand;
		query?: typeof queryPerformanceState;
		audioContextTime?: () => number;
		notify?: RescueNotify;
		/** AUDIO-DEVICE-07: MAIN is the macOS default output (the Mac app). */
		mainIsSystemOutput?: boolean;
	} = {}
): Promise<RescueUiRestoreResult> {
	const dispatch = opts.dispatch ?? dispatchPerformanceCommand;
	const query = opts.query ?? queryPerformanceState;
	const notify = opts.notify ?? pushToast;
	const mainIsSystemOutput = opts.mainIsSystemOutput ?? mainFollowsSystemOutput();
	const snapshot = plan.snapshot;
	const outcomes: RescueRestoreResult['decks'] = {};

	await dispatch({ type: 'crossfader', value: snapshot.mixer.crossfader });
	await dispatch({ type: 'master_volume', value: snapshot.mixer.master });
	if (snapshot.deck_layout !== undefined) {
		uiPrefs.deck_layout = snapshot.deck_layout;
	}

	for (const deckId of DECK_IDS) {
		const outcome = await _restoreLayoutOnlyDeck(dispatch, query, deckId, snapshot);
		outcomes[String(deckId)] = {
			outcome,
			stable_id: snapshot.decks[deckId].stable_id
		};
	}
	const sinks = await _restoreSinks(dispatch, query, snapshot, notify, mainIsSystemOutput);

	if (plan.mode === 'layout') {
		for (const deckId of DECK_IDS) {
			if (outcomes[String(deckId)].outcome === 'missing') continue;
			await dispatch({ type: 'play', deck: deckId, playing: false });
			outcomes[String(deckId)] = {
				outcome: 'paused',
				stable_id: snapshot.decks[deckId].stable_id
			};
		}
		return {
			snapshot_id: 'ui',
			captured_at_ms: snapshot.captured_at_ms,
			mode: plan.mode,
			decks: outcomes,
			sinks
		};
	}

	const playTargets = DECK_IDS.filter(
		(deckId) => snapshot.decks[deckId].playing && outcomes[String(deckId)].outcome !== 'missing'
	);
	const contextTime =
		opts.audioContextTime?.() ??
		(typeof engine.contextTimeNowSec === 'function' ? engine.contextTimeNowSec() : 0);
	const schedule = planRescueSimultaneousPlay(
		playTargets.map((deck) => ({
			deck,
			beat_phase_ms: null
		})),
		contextTime
	);
	await Promise.all(
		schedule.map(({ deck, startAtContextTime }) =>
			dispatch({
				type: 'play',
				deck,
				playing: true,
				start_at_context_sec: startAtContextTime
			})
		)
	);

	for (const deckId of DECK_IDS) {
		const deck = snapshot.decks[deckId];
		const prior = outcomes[String(deckId)];
		if (prior.outcome === 'missing') continue;
		if (deck.playing) {
			const state = query().decks[deckId];
			outcomes[String(deckId)] = {
				outcome: state.playing || state.audible ? 'resumed' : 'paused',
				stable_id: deck.stable_id
			};
		} else {
			outcomes[String(deckId)] = { outcome: 'paused', stable_id: deck.stable_id };
		}
	}

	return {
		snapshot_id: 'ui',
		captured_at_ms: snapshot.captured_at_ms,
		mode: plan.mode,
		decks: outcomes,
		sinks
	};
}

async function _fetchRestorePlan(
	fetchFn: typeof globalThis.fetch,
	play: boolean,
	snapshot_id?: string
): Promise<{ meta: { id: string; captured_at_ms: number; age_ms: number }; snapshot: RescueSnapshot; mode: 'layout' | 'play' } | null> {
	const listResponse = await fetchFn(`${API_BASE}/api/v1/rescue/snapshots`);
	if (!listResponse.ok) return null;
	const listBody = (await listResponse.json()) as {
		snapshots: Array<{ id: string; captured_at_ms: number; age_ms: number }>;
	};
	const newest = listBody.snapshots[0];
	if (newest === undefined) return null;
	const restoreResponse = await fetchFn(`${API_BASE}/api/v1/rescue/restore`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
		body: JSON.stringify({ play, snapshot_id: snapshot_id ?? newest.id })
	});
	if (!restoreResponse.ok) return null;
	const restoreBody = (await restoreResponse.json()) as {
		mode: 'layout' | 'play';
		payload: unknown;
	};
	const snapshot = parseRescueSnapshot(restoreBody.payload);
	if (snapshot === null) return null;
	return { meta: newest, snapshot, mode: restoreBody.mode };
}

export async function runPerformanceRescueAutoRestore(
	opts: PerformanceRescueOptions = {}
): Promise<boolean> {
	const location =
		opts.location ??
		(typeof window !== 'undefined' ? window.location : undefined);
	if (location === undefined || location.pathname !== '/performance') {
		return false;
	}
	const storage = opts.storage ?? (typeof window !== 'undefined' ? window.localStorage : undefined);
	if (storage === undefined) throw new Error('rescue auto-restore needs a storage to read the clean-exit stamp');
	// RESCUE-17257: this session has now chosen a mode and decided its restore, so the
	// last quit's stamp is spent: a crash later in this session must read as a crash.
	const cleanExitAt = readCleanExitStamp(storage);
	clearCleanExitStamp(storage);
	const context = performanceContextFromSearch(location.search);
	// PERFMODE-17227: the ring is a Gig's crash rescue. Opening Practice does not
	// reload (or, inside 10 minutes, resume) the last Gig's decks into a rehearsal.
	if (context === 'practice') return false;
	const fetchFn = opts.fetch ?? globalThis.fetch.bind(globalThis);
	const now = opts.now ?? (() => Date.now());
	const dispatch = opts.dispatch ?? dispatchPerformanceCommand;
	const query = opts.query ?? queryPerformanceState;
	const listResponse = await fetchFn(`${API_BASE}/api/v1/rescue/snapshots`);
	if (!listResponse.ok) return false;
	const listBody = (await listResponse.json()) as {
		snapshots: Array<{ id: string; captured_at_ms: number; age_ms: number }>;
	};
	const newest = listBody.snapshots[0];
	const decision = decideLaunchRestore({
		context,
		last_exit: lastExitFrom(cleanExitAt, newest?.captured_at_ms ?? null),
		rescue_age_ms: newest?.age_ms ?? null
	});
	console.info(`[launch-restore] ${decision.reason}`);
	if (newest === undefined || decision.rescue === 'skip') return false;
	const play = decision.rescue === 'play';
	const planRow = await _fetchRestorePlan(fetchFn, play, newest.id);
	if (planRow === null) return false;
	await executeRescueRestore(
		{ snapshot: planRow.snapshot, mode: planRow.mode },
		{
			dispatch,
			query,
			audioContextTime: () => engine.contextTimeNowSec()
		}
	);
	if (!play) {
		pushToast(formatRescueAgeToast(planRow.snapshot.captured_at_ms, now()), 'info');
	}
	return true;
}

export async function postRescueRestore(
	body: { play: boolean; snapshot_id?: string },
	fetchFn: typeof globalThis.fetch = globalThis.fetch.bind(globalThis)
): Promise<RescueRestoreResult> {
	const response = await fetchFn(`${API_BASE}/api/v1/rescue/restore`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
		body: JSON.stringify(body)
	});
	if (!response.ok) {
		throw new Error(`rescue restore failed: HTTP ${response.status}`);
	}
	return (await response.json()) as RescueRestoreResult;
}
