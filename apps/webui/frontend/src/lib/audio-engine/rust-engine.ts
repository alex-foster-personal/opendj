/**
 * Rust engine mode's connection to `odj-audio`: start and connect, load a
 * library track with its beatgrid, forward the commands the engine plays as
 * sent, and mirror the engine's state onto the page's stores. Loaded only
 * with the mode (see `rust-mode.svelte.ts`).
 */
import { API_BASE } from '$lib/api/base';
import { runAutomaticMasterElection, runAutomaticRejoin } from '$lib/rb/automatic-handoff-runners';
import { getTrack } from '$lib/api';
import { normalizeRating } from '$lib/rating';
import { fetchAnlzForDeckLoad } from '$lib/components/rb/wave/anlz-cache.svelte';
import {
	_hotCueRevisionsFrom,
	deckStates,
	mixerState,
	pitchRanges
} from '$lib/player/state.svelte';
import { fetchHotCueSlots } from '$lib/rb/api-rb';
import { displayLoopFrom } from '$lib/rb/beat-sync-math';
import { createFrameBackstop, notePositionSample } from '$lib/rb/engine-clock-reports';
import { noteEngineMasterRms } from '$lib/rb/master-silence-report';
import { setMasterMuted } from '$lib/player/master-mute.svelte';
import type { DeckState } from '$lib/rb/deck-state-types';
import { hotCuesFromSlots } from '$lib/rb/hot-cue-from-anlz';
import { holdStoredHotCues } from '$lib/rb/hot-cue-auto-load';
import { uiPrefs } from '$lib/rb/prefs.svelte';
import { registerEqVoicingForwarder } from '$lib/rb/eq-voicing';
import { registerTrimRangeApplier } from '$lib/rb/trim-law';
import { clearWaveGains, parseWaveGains, setDeckWaveGains } from '$lib/rb/wave-eq-gains.svelte';
import {
	installPerformanceHotCueDriver,
	runSyncScopedWork,
	type PerformanceCommand
} from '$lib/rb/performance-ipc.svelte';
import {
	AUDIO_ENGINE_PATH,
	AudioEngineClient,
	type AudioEngineStatus,
	type EngineLoadFailed,
	type EngineState
} from './client';
import {
	DECKS,
	type DeckId,
	displayLoops,
	engineLoadsInFlight,
	link,
	loadFences,
	notify,
	send,
	type RustToast
} from './rust-link';
import { PAGE_DECIDED, rustMode } from './rust-mode.svelte';
import { rawAnlz } from '$lib/rb/anlz-raw';
import { applyTrackKeyFields } from '$lib/rb/deck-key-fields';
import { deckAutoGainDb } from '$lib/rb/auto-gain';
import { applyTrackLoadChannelReset } from '$lib/rb/track-load-reset';
import {
	deckAutoGain,
	deckAutoGainApplied,
	freshTrackAutoGain,
	publishDeckAutoGain,
	registerAutoGainApplier,
	settleTrackAutoGain
} from '$lib/rb/auto-gain.svelte';
import {
	cancelArmedJump,
	decideOnPage,
	electAndRejoin,
	invalidateRustPhaseLocks,
	maybeLevelHandoff,
	maybeLevelHandoffTick,
	phaseLockTick,
	clearRustKeySyncBaseline,
	installKeySyncFollowRunner,
	rustHotCueDriver,
	rustMaster
} from './rust-transport';

let rafId: number | null = null;
let connecting: Promise<AudioEngineClient> | null = null;
/** Bumped on every practice or performance release so a stale connect cannot publish. */
let connectionEpoch = 0;

function _stopRaf(): void {
	if (rafId !== null && typeof cancelAnimationFrame !== 'undefined') {
		cancelAnimationFrame(rafId);
		rafId = null;
	}
}

/**
 * Drop the page's odj-audio socket and playhead mirror. The supervisor keeps
 * running; the next owner calls `connectRustEngine` again. Used when /practice
 * ends its claim so /performance can reconnect with a fresh token.
 */
export function releaseRustEngineConnection(): void {
	connectionEpoch += 1;
	_stopRaf();
	connecting = null;
	const client = link.client;
	link.client = null;
	link.lastState = null;
	registerEqVoicingForwarder(null);
	if (client !== null) client.close();
	if (rustMode.enabled && rustMode.status !== 'error') {
		rustMode.status = 'off';
		rustMode.error = null;
	}
}

async function _json(path: string, init?: RequestInit): Promise<unknown> {
	const res = await fetch(`${API_BASE}${path}`, init);
	const body = await res.json().catch(() => null);
	if (!res.ok) {
		const b = (body ?? {}) as {
			error?: string;
			message?: string;
			detail?: unknown;
		};
		const why =
			b.message ?? (typeof b.detail === 'string' ? b.detail : JSON.stringify(b.detail ?? b));
		throw new Error(`${path} answered ${res.status}: ${b.error ?? ''} ${why}`.trim());
	}
	return body;
}

const _post = (path: string, body: unknown) =>
	_json(path, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify(body)
	});

async function _startEngine(): Promise<void> {
	let s = (await _json(AUDIO_ENGINE_PATH)) as AudioEngineStatus;
	if (s.state !== 'running' && s.state !== 'starting' && s.state !== 'restarting') {
		s = (await _post(`${AUDIO_ENGINE_PATH}/start`, {
			clock: rustMode.clock
		})) as AudioEngineStatus;
	}
	const deadline = performance.now() + 10_000;
	while (s.state !== 'running') {
		if (s.state === 'failed' || s.state === 'unavailable' || s.state === 'stopped') {
			throw new Error(`the Rust audio engine is ${s.state}: ${s.error ?? 'no reason given'}`);
		}
		if (performance.now() > deadline)
			throw new Error(`the Rust audio engine is still ${s.state} after 10 s`);
		await new Promise((r) => setTimeout(r, 100));
		s = (await _json(AUDIO_ENGINE_PATH)) as AudioEngineStatus;
	}
}

/** Connect (starting the engine if needed). Reused while the socket lives. */
export async function connectRustEngine(): Promise<AudioEngineClient> {
	if (link.client?.connected) return link.client;
	if (connecting !== null) return connecting;
	const epoch = connectionEpoch;
	rustMode.status = 'starting';
	connecting = (async () => {
		let pendingClient: AudioEngineClient | null = null;
		try {
			await _startEngine();
			if (epoch !== connectionEpoch) {
				throw new Error('the Rust audio engine connect was released before it finished');
			}
			const c = new AudioEngineClient({
				fetch: (url) => fetch(url),
				openSocket: (url) => new WebSocket(url) as never,
				now: () => performance.now(),
				apiBase: API_BASE,
				// A load waits on decode; everything else is one block away.
				commandTimeoutMs: 60_000
			});
			pendingClient = c;
			await c.connect();
			if (epoch !== connectionEpoch) {
				c.close();
				throw new Error('the Rust audio engine connect was released before it finished');
			}
			// A restarted engine counts frames from zero again, and its EQ is
			// not the old one's until its own state says so.
			link.lastState = null;
			clearWaveGains();
			for (const k of DECKS) {
				if (loadFences[k] !== Infinity) loadFences[k] = -1;
			}
			c.onState(mirrorEngineState);
			c.onLoadFailed(applyLoadFailed);
			// The engine outlives the page: after a reload it still holds the
			// previous page's decks. Silence what this page does not show.
			await Promise.all(
				DECKS.filter((d) => deckStates[d].stable_id === null).map((d) =>
					c.send({ type: 'unload', deck: d })
				)
			);
			// Issue #10108: the engine starts on the +6 dB law; give it this page's range.
			await c.send({ type: 'trim_range', db: uiPrefs.trim_range_db });
			// Issue #10127: the engine starts on the default corners; give it the saved set, then follow changes.
			let sentVoicing: typeof uiPrefs.eq_voicing;
			do {
				sentVoicing = uiPrefs.eq_voicing;
				await c.send({ type: 'eq_voicing', set: sentVoicing });
				if (epoch !== connectionEpoch) {
					throw new Error('the Rust audio engine connect was released before it finished');
				}
			} while (sentVoicing !== uiPrefs.eq_voicing);
			registerEqVoicingForwarder((set) => {
				if (link.client !== c || !c.connected) return;
				c.send({ type: 'eq_voicing', set }).catch((e: unknown) =>
					notify(
						`EQ voicing ${set} did not reach the Rust engine: ${e instanceof Error ? e.message : String(e)}`,
						'error'
					)
				);
			});
			link.client = c;
			rustMode.notBuilt = [...c.notBuilt];
			rustMode.status = 'connected';
			rustMode.error = null;
			_startRaf();
			return c;
		} catch (e) {
			pendingClient?.close();
			if (epoch === connectionEpoch) {
				rustMode.status = 'error';
				rustMode.error = e instanceof Error ? e.message : String(e);
			}
			throw e;
		} finally {
			if (epoch === connectionEpoch) connecting = null;
		}
	})();
	return connecting;
}

/**
 * Run a command this mode owns (`ENGINE_COMMANDS`) on the engine; the eager
 * hook in `rust-mode.svelte.ts` has already refused the Web Audio only ones.
 */
export async function executeRustCommand(command: PerformanceCommand): Promise<void> {
	await connectRustEngine();
	if (command.type === 'load') {
		cancelArmedJump(command.deck);
		await loadRustDeck(command.deck, command.stable_id, {
			...(command.edit_id === undefined ? {} : { edit_id: command.edit_id }),
			...(command.in_ms === undefined ? {} : { in_ms: command.in_ms }),
			...(command.out_ms === undefined ? {} : { out_ms: command.out_ms })
		});
		if (command.in_ms !== undefined) {
			const seek = {
				type: 'seek' as const,
				deck: command.deck,
				position_ms: command.in_ms,
				quantize: false
			};
			await send(seek);
			applyAcknowledged(seek);
		}
		return;
	}
	if (PAGE_DECIDED.has(command.type)) {
		await decideOnPage(command);
		return;
	}
	// refuseIfMaster never crosses the wire: performance-ipc has already
	// enforced it, and odj-audio has no master election, so it refuses the flag.
	// Only load and unload carry it, and load never reaches this line.
	await send(command.type === 'unload' ? { type: 'unload', deck: command.deck } : command);
	applyAcknowledged(command);
	if (command.type === 'unload') {
		publishDeckAutoGain(command.deck, { state: 'empty' });
		cancelArmedJump(command.deck);
		if (rustMaster.deck === command.deck) await electAndRejoin({ force: true, reason: 'unload' });
	}
}

/** Stand in for the engine connection in unit tests. */
export function installRustEngineClientForTest(fake: AudioEngineClient | null): void {
	link.client = fake;
	rustMode.status = fake === null ? 'off' : 'connected';
	rustMode.notBuilt = fake === null ? [] : [...fake.notBuilt];
}

let active = false;

/** AUTOGAIN-02 in this mode: the engine applies auto gain at its trim stage
 * (`auto_gain` command, apps/audio-engine/src/mixer.rs trim_stage_gain). */
function _sendAutoGain(deck: DeckId): Promise<void> {
	const sent = deckAutoGain[deck];
	const db = deckAutoGainDb(sent);
	const refused = (why: string): void => {
		if (sent.state === 'empty') return;
		link.toast?.(`Deck ${deck} auto gain was not applied: ${why}`, 'error');
		// What the deck applies is unknown now: never leave it reading as
		// matched. The error state is 0 dB and is sent again in turn; it is
		// not re-published if that fails too, so this cannot loop.
		if (sent.state === 'ready' && deckAutoGain[deck] === sent) {
			publishDeckAutoGain(deck, {
				state: 'error',
				stable_id: sent.value.stable_id,
				message: `the Rust engine did not acknowledge ${db} dB (${why}); the gain it applies is unknown`
			});
		}
	};
	if (link.client === null || link.client === undefined) {
		refused('no engine connection');
		return Promise.resolve();
	}
	return link.client.send({ type: 'auto_gain', deck, db }).then(
		() => undefined,
		(error: unknown) => refused(error instanceof Error ? error.message : String(error))
	);
}

/** Take over the page's hot-cue seam. Runs once, when the mode's code loads. */
export function activateRustEngineMode(toast: RustToast | null): void {
	if (toast !== null) link.toast = toast;
	if (active) return;
	active = true;
	installKeySyncFollowRunner((work) => runSyncScopedWork(work));
	// HOTCUE-LOOP-01: a loop hot cue engages its stored range on this engine.
	installPerformanceHotCueDriver({
		...rustHotCueDriver,
		engageLoop: (deck, loop) => executeRustCommand({ type: 'loop', deck, loop, quantize: false })
	});
	registerAutoGainApplier(_sendAutoGain);
	registerTrimRangeApplier(() => void _sendTrimRange());
}

/** Issue #10108 in this mode: the engine applies the TRIM range law at every
 * deck's trim stage (`trim_range` command, apps/audio-engine/src/mixer.rs). */
function _sendTrimRange(): Promise<void> {
	const db = uiPrefs.trim_range_db;
	const refused = (why: string): void => {
		link.toast?.(`The TRIM range +${db} dB was not applied: ${why}`, 'error');
	};
	if (link.client === null || link.client === undefined) return Promise.resolve();
	return link.client.send({ type: 'trim_range', db }).then(
		() => undefined,
		(error: unknown) => refused(error instanceof Error ? error.message : String(error))
	);
}

/**
 * Publish a loading track's metadata, waveform and key on its deck in one
 * synchronous step (OPEN-DJ-BE-E2: anything that reads a deck with a
 * stable_id expects its title; #14911: never a frame with the old peaks under
 * the new title). Runs early, from /anlz and the track read, and again once
 * the engine has the track.
 */
function _publishRustTrack(
	deck: DeckId,
	stable_id: string,
	edit: { edit_id?: string; in_ms?: number; out_ms?: number },
	track: Awaited<ReturnType<typeof getTrack>>['track'],
	anlz: Awaited<ReturnType<typeof fetchAnlzForDeckLoad>>
): void {
	const st = deckStates[deck];
	clearRustKeySyncBaseline(deck);
	clearRustDeck(st);
	st.stable_id = stable_id;
	st.edit_id = edit.edit_id ?? null;
	st.edit_in_ms = edit.in_ms ?? null;
	st.edit_out_ms = edit.out_ms ?? null;
	st.source_path =
		typeof track.file_path === 'string' && track.file_path.length > 0 ? track.file_path : null;
	st.title = track.title ?? null;
	st.artist = track.artist ?? null;
	st.rating = normalizeRating(track.rating ?? null);
	applyTrackKeyFields(st, track);
	// Until the engine's first state message says how long the decoded audio is.
	st.duration_ms = edit.out_ms ?? track.duration_ms ?? null;
	st.anlz = rawAnlz(anlz);
	st.anlz_error = null;
	st.bpm = anlz.beatgrid.bpm ?? track.bpm ?? null;
	st.has_rb_mapping = track.has_rb_mapping;
	st.loop = displayLoopFrom(anlz.cues, anlz.beatgrid.beats);
	displayLoops[deck] = st.loop;
}

/** Load a library track: the page's metadata fetches plus the engine load. */
export async function loadRustDeck(
	deck: DeckId,
	stable_id: string,
	edit: { edit_id?: string; in_ms?: number; out_ms?: number } = {}
): Promise<void> {
	if (stable_id.length === 0) throw new Error('load: stable_id must be non-empty');
	if (
		(edit.in_ms !== undefined || edit.out_ms !== undefined) &&
		(edit.in_ms === undefined ||
			edit.out_ms === undefined ||
			!Number.isInteger(edit.in_ms) ||
			!Number.isInteger(edit.out_ms) ||
			edit.in_ms < 0 ||
			edit.in_ms >= edit.out_ms)
	) {
		throw new RangeError('load: edit window must satisfy integer 0 <= in_ms < out_ms');
	}
	invalidateRustPhaseLocks(deck);
	deckStates[deck].load_generation += 1;
	const generation = deckStates[deck].load_generation;
	loadFences[deck] = Infinity;
	holdLoadFailures(deck);
	const current = (): boolean => deckStates[deck].load_generation === generation;
	const trackRead = getTrack(stable_id);
	const anlzRead = fetchAnlzForDeckLoad(stable_id);
	// #14911: the waveform, title and key come from stored analysis, so they are
	// drawn as soon as /anlz and the track read land, not after the engine has
	// decoded. A playing deck keeps its track on screen until the engine swaps it.
	const earlier = deckStates[deck].playing ? null : { ...deckStates[deck] };
	let paintedEarly = false;
	void Promise.all([trackRead, anlzRead]).then(
		([trackRes, anlz]) => {
			if (earlier === null || !current() || (engineLoadsInFlight[deck] ?? 0) === 0) return;
			_publishRustTrack(deck, stable_id, edit, trackRes.track, anlz);
			paintedEarly = true;
		},
		() => {}
	);
	engineLoadsInFlight[deck] = (engineLoadsInFlight[deck] ?? 0) + 1;
	let trackRes, anlz, slots, loaded: unknown, autoGain;
	try {
		[trackRes, anlz, slots, loaded, autoGain] = await Promise.all([
			trackRead,
			anlzRead,
			fetchHotCueSlots(stable_id),
			_post(`${AUDIO_ENGINE_PATH}/load`, {
				deck,
				stable_id,
				...(edit.out_ms != null ? { out_ms: edit.out_ms } : {})
			}),
			settleTrackAutoGain(stable_id)
		]);
	} catch (error) {
		// The engine still holds the earlier track: put it back on screen if the
		// early paint replaced it, then a failure that ended it lands now.
		if (paintedEarly && earlier !== null && current()) {
			Object.assign(deckStates[deck], earlier);
			displayLoops[deck] = earlier.loop;
		}
		releaseLoadFailures(deck, null);
		throw error;
	} finally {
		engineLoadsInFlight[deck] = Math.max(0, (engineLoadsInFlight[deck] ?? 1) - 1);
		loadFences[deck] = link.lastState?.frame ?? -1;
	}
	// #14911: a newer load owns the deck now; this one's track must not paint over it.
	if (!current()) return;
	// A pref or offset change while the engine loaded: re-read, never commit a superseded gain.
	autoGain = await freshTrackAutoGain(autoGain);
	if (!current()) return;
	const st = deckStates[deck];
	_publishRustTrack(deck, stable_id, edit, trackRes.track, anlz);
	st.hot_cues = hotCuesFromSlots(holdStoredHotCues(deck, slots, uiPrefs.hot_cue_auto_load)); // DECKCTL-9769
	st.hot_cue_revisions = _hotCueRevisionsFrom(slots);
	publishDeckAutoGain(deck, autoGain);
	// The load is not done until the engine took the gain (or refused it, which
	// shows as AG ERR at 0 dB).
	await deckAutoGainApplied(deck);
	const loadedPath =
		typeof loaded === 'object' &&
		loaded !== null &&
		'path' in loaded &&
		typeof loaded.path === 'string'
			? loaded.path
			: null;
	releaseLoadFailures(deck, loadedPath);
	await resetRustChannelOnLoad(deck, generation, stable_id);
	link.client?.send({ type: 'engine_state' }).catch(() => {});
}

/**
 * DECKGAP-7691 in this mode: the native load keeps the channel strip, so the
 * chosen resets (level, trim, EQ, filter) go out as ordinary mixer commands,
 * each published only once the engine acknowledges it, and only while this
 * load is still the deck's latest. Stems have no native control yet.
 */
export async function resetRustChannelOnLoad(
	deck: DeckId,
	generation: number,
	stableId: string
): Promise<void> {
	const commands: PerformanceCommand[] = [];
	applyTrackLoadChannelReset(mixerState.channels[deck], {
		setFader: (value) => commands.push({ type: 'fader', deck, value }),
		setTrim: (value) => commands.push({ type: 'trim', deck, value }),
		setFilter: (value) => commands.push({ type: 'filter', deck, value }),
		setEq: (band, value) => commands.push({ type: 'eq', deck, band, value })
	});
	for (const command of commands) {
		const st = deckStates[deck];
		if (st.load_generation !== generation || st.stable_id !== stableId) return;
		await send(command);
		applyAcknowledged(command);
	}
}

/** Per deck, while a load is in flight there: the late decode failures heard
 * meanwhile. The engine can answer a load on its head and fail its rest
 * before the page has published that load, so a failure is held until then
 * rather than dropped against a deck that shows no track yet. */
const heldLoadFailures: Partial<Record<DeckId, EngineLoadFailed[]>> = {};

/** A load starts on `deck`: hold the failures heard until it is published. */
export function holdLoadFailures(deck: DeckId): void {
	heldLoadFailures[deck] = [];
}

/** The load on `deck` is settled. Published with the engine's file `path`,
 * the held failures for that file end it; one naming another file ended
 * the earlier load this one replaced, and is dropped. Not published (`null`),
 * every held failure lands on the earlier track the deck still shows. */
export function releaseLoadFailures(deck: DeckId, path: string | null): void {
	const held = heldLoadFailures[deck] ?? [];
	delete heldLoadFailures[deck];
	for (const e of held) {
		if (path === null || e.path === undefined || e.path === path) applyLoadFailed(e);
	}
}

/** Reset what a load publishes. Rust-mode twin of the Web Audio engine's
 * private `_clearLoadedTrackState`, minus its Web Audio runtime. */
export function clearRustDeck(st: DeckState): void {
	clearRustKeySyncBaseline(st.deck_id);
	clearWaveGains(st.deck_id);
	st.playing = false;
	st.audible = false;
	st.transport_pending = false;
	st.stable_id = null;
	st.edit_id = null;
	st.edit_in_ms = null;
	st.edit_out_ms = null;
	st.source_path = null;
	st.title = null;
	st.artist = null;
	st.rating = null;
	st.bpm = null;
	st.key = null;
	st.duration_ms = null;
	st.position_ms = 0;
	st.cue_ms = null;
	st.pitch = 1;
	st.loop = null;
	st.hot_cues = [];
	st.anlz = null;
	st.anlz_error = null;
	st.processor_error = null;
	st.sync_error = null;
}

/** Knob positions follow what the engine accepted, not the state feed, so a
 * dragged control never jumps back to a 30 Hz-old value. */
export function applyAcknowledged(command: PerformanceCommand): void {
	switch (command.type) {
		case 'trim':
			mixerState.channels[command.deck].trim = command.value;
			break;
		case 'eq':
			mixerState.channels[command.deck][`eq_${command.band}`] = command.value;
			break;
		case 'filter':
			mixerState.channels[command.deck].filter = command.value;
			break;
		case 'fader':
			mixerState.channels[command.deck].fader = command.value;
			break;
		case 'stem_gain':
			deckStates[command.deck].stems.controls[command.stem].gain = command.value;
			break;
		case 'stem_eq_mode':
			mixerState.channels[command.deck].stem_eq_mode = command.enabled;
			break;
		case 'assign':
			mixerState.channels[command.deck].assign = command.assign;
			break;
		case 'crossfader':
			mixerState.crossfader = command.value;
			break;
		case 'master_volume':
			mixerState.master = command.value;
			break;
		case 'master_mute':
			// The TopBar renders isMasterMuted(): only the engine's ack flips it (#12209).
			setMasterMuted(command.muted, { persist: command.persist !== false });
			break;
		case 'pitch_range':
			pitchRanges[command.deck] = command.range;
			break;
		case 'master_tempo':
			deckStates[command.deck].master_tempo_enabled = command.enabled;
			break;
		case 'key_nudge': {
			const st = deckStates[command.deck];
			st.key_shift_semitones = (st.key_shift_semitones ?? 0) + command.semitones;
			break;
		}
		case 'unload':
			clearRustDeck(deckStates[command.deck]);
			break;
	}
	const LEVEL_HANDOFF_ACKS = new Set([
		'trim',
		'eq',
		'filter',
		'fader',
		'stem_gain',
		'stem_eq_mode',
		'assign',
		'crossfader',
		'master_volume'
	]);
	if (LEVEL_HANDOFF_ACKS.has(command.type)) maybeLevelHandoff();
}

/** A decode that failed after the head loaded: the engine has already
 * unloaded the deck, so the page clears it too and says why, rather than
 * showing a track whose audio is gone. */
export function applyLoadFailed(e: EngineLoadFailed): void {
	const held = heldLoadFailures[e.deck as DeckId];
	if (held !== undefined) {
		held.push(e);
		return;
	}
	const st = deckStates[e.deck as DeckId];
	if (st === undefined || st.stable_id === null) return;
	clearRustDeck(st);
	publishDeckAutoGain(e.deck as DeckId, { state: 'empty' });
	st.processor_error = `${e.error.code}: ${e.error.message}`;
	// As an explicit unload does: no armed jump survives, and a master that
	// lost its audio hands sync to the next deck rather than lingering.
	const deck = e.deck as DeckId;
	cancelArmedJump(deck);
	if (rustMaster.deck === deck)
		void runAutomaticRejoin(async () => {
			if (
				rustMaster.deck !== deck ||
				deckStates[deck].stable_id !== null ||
				loadFences[deck] === Infinity
			)
				return;
			await electAndRejoin({ force: true, reason: 'unload' });
		}).catch((error: unknown) => {
			st.sync_error = `Beat Sync re-join failed: ${error instanceof Error ? error.message : String(error)}`;
		});
}

/** Transport truth from the engine: play state, tempo, loop, length, key. */
export function mirrorEngineState(s: EngineState): void {
	link.lastState = s;
	// The master meter, off the state feed rather than a frame clock, so a
	// hidden or occluded window keeps a live reading (ui-mirror audio_health).
	noteEngineMasterRms(s.master.rms, Date.now());
	let masterStopped: { deck: DeckId; stableId: string; generation: number } | null = null;
	let playStateChanged = false;
	for (const d of s.decks) {
		const deck = d.deck as DeckId;
		const st = deckStates[deck];
		if (st === undefined || st.stable_id === null) continue;
		if (s.frame <= (loadFences[deck] ?? -1)) continue;
		// Every report is validated; a deck the engine says is unloaded paints
		// unscaled rather than under its last track's EQ.
		const waveGains = parseWaveGains(d.wave_gains);
		setDeckWaveGains(deck, d.loaded ? waveGains : null);
		// A track that plays out stops in the engine, not on a command.
		if (st.playing && !d.playing && rustMaster.deck === deck) {
			masterStopped = { deck, stableId: st.stable_id, generation: st.load_generation };
		}
		if (st.playing !== d.playing) playStateChanged = true;
		st.playing = d.playing;
		st.audible = d.playing;
		st.transport_pending = false;
		st.pitch = d.tempo;
		if (d.loaded)
			st.duration_ms =
				st.edit_out_ms === null ? d.duration_ms : Math.min(d.duration_ms, st.edit_out_ms);
		// The memory cue is the page's: pause and CUE set it, snapped to the
		// grid. The engine's own unsnapped cue is not mirrored.
		// Key lock and key shift as the engine plays them. A build without the
		// time-stretcher plays varispeed and unshifted, so MT shows off rather
		// than lit over audio that is not key-locked.
		if (d.master_tempo !== undefined) rustMode.keyLock = true;
		st.master_tempo_enabled = d.master_tempo ?? false;
		st.key_shift_semitones = d.key_shift_semitones ?? 0;
		st.loop = d.loop
			? {
					in_ms: d.loop.in_ms,
					out_ms: d.loop.out_ms,
					engaged: true,
					beat_length: d.loop.beat_length
				}
			: (displayLoops[d.deck as DeckId] ?? null);
		if (!d.playing) st.position_ms = d.position_ms;
	}
	// Not awaited: a state frame must not wait on a re-join. Main's election
	// runner owns this path (staleness guards skip a handoff whose deck
	// reloaded, resumed, or is mid-load). Load failure uses the counted
	// re-join runner instead; nesting both on one turn deadlocks the scheduler.
	// `_reanchor` reports a follower that cannot lock in its own sync_error.
	if (masterStopped !== null) {
		const ended = masterStopped;
		// Not awaited: a state frame must not wait on a re-join; `_reanchor`
		// reports a follower that cannot lock in its own sync_error. The
		// election runner still serializes the handoff, and a stale frame
		// (replacement load, or the master already playing again) is ignored.
		void runAutomaticMasterElection(async () => {
			const st = deckStates[ended.deck];
			if (
				rustMaster.deck !== ended.deck ||
				st.playing ||
				st.stable_id !== ended.stableId ||
				st.load_generation !== ended.generation ||
				loadFences[ended.deck] === Infinity
			) {
				return;
			}
			await electAndRejoin({ force: true, reason: 'natural-end' }); // a master that played out always hands off
		}).catch((error: unknown) => {
			const message = error instanceof Error ? error.message : String(error);
			rustMode.error = message;
			const master = rustMaster.deck;
			if (master !== null) {
				deckStates[master].sync_error = `Beat Sync re-join failed: ${message}`;
			}
		});
	}
	// Each frame is a fresh playhead for both decks: keep followers on phase.
	if (playStateChanged) maybeLevelHandoff();
	phaseLockTick();
	maybeLevelHandoffTick();
}

function _startRaf(): void {
	if (rafId !== null || typeof requestAnimationFrame === 'undefined') return;
	const tick = () => {
		rafId = requestAnimationFrame(tick);
		const { client, lastState } = link;
		if (client === null || lastState === null) return;
		for (const d of lastState.decks) {
			const st = deckStates[d.deck as DeckId];
			if (st === undefined || st.stable_id === null || !d.playing) continue;
			if (lastState.frame <= (loadFences[d.deck as DeckId] ?? -1)) continue;
			const p = client.positionMs(d.deck);
			if (p === null) continue;
			st.position_ms = p;
			notePositionSample(d.deck as DeckId, st, performance.now()); // every playhead projects from this instant (ANIM-CLOCK-01)
		}
	};
	rafId = requestAnimationFrame(tick);
	// AUDIOLIVE-11: AutoPlay and the IPC snapshot read this mirror, and an
	// occluded window delivers no frames, so a stalled frame is run from a timer.
	createFrameBackstop(
		() => rafId,
		() => {
			if (rafId !== null) cancelAnimationFrame(rafId);
			tick();
		}
	).arm();
}
