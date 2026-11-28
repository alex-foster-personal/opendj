/** Push a human-readable projection of the live performance screen to engine. */
import { launchMirrorSnapshot, loadingGlassMirrorSnapshot } from '$lib/launch/launch-state.svelte';
import { startMenuMirrorSnapshot } from '$lib/launch/start-menu-state.svelte';
import { releaseBody } from '$lib/api/release-body';
import { MIRROR_CLIENT_ID, uiMirrorOwner } from './ui-mirror-owner';
export { MIRROR_CLIENT_ID } from './ui-mirror-owner';
import { toasts } from '$lib/stores.svelte';
import { audioContextState } from './audio-engine.svelte';
import { masterSilenceState, outputDeviceLivenessState } from './master-silence-report';
import { readAutoPlayStall } from './autoplay-stall.svelte';
import { readAutoPlayFallback } from './autoplay-fallback-log';
import { readAutoPlayMirrorStatus } from './auto-play.svelte';
import { readAutoPlayDecisionMirror } from './auto-play-early.svelte';
import { readAutoPlayNextMirror } from './auto-play-next.svelte';
import { autoPlayHandoffInFlight } from './auto-play-plan-gate';
import { readLastDeckStop } from './deck-stop-log';
import { queryPerformanceState } from './performance-ipc.svelte';
import { masterClockMirror, type MasterClockMirror } from './master-clock-mirror';
import { getDeckState } from '$lib/components/rb/wave/engine-accessor';
import { getAnlzEntry } from '$lib/components/rb/wave/anlz-cache.svelte';
import { masterAnlzForDeck, masterClockForRows } from '$lib/components/rb/wave/wave-row-deckux-overlays';
import { hasTrustedBeatGrid } from '$lib/player/grid-features';
import { refreshHeadphoneSignals } from '$lib/player/headphones';
import { installAgentOrderPoll, readAgentPlanMirror } from './agent-orders';
import type { TabLeadership } from './tab-leadership';
import { createLeasedMirrorPublisher, MIRROR_PATH } from './leased-mirror-publisher';
import { readXrunSentinelMirror } from './xrun-sentinel';
import { audioOutputHealth } from '$lib/rb/audio-output-health.svelte';
import { outputTopologyMirror } from '$lib/rb/audio-output-status.svelte';
import { readPerfEvents, recordPerfEvent } from './perf-event-log';
import { buildAudioHealthMirror } from './audio-health-mirror';
import { readStatusDotsMirror } from './status-dots-mirror';
import {
	browserLongTaskObserver,
	classifyMirrorPublishGap,
	createMirrorGapTracker,
	mirrorStallMessage
} from './mirror-publish-stall';
import { startMirrorPublishTicker } from './mirror-publish-ticker';
import { countVisibleTrackRows } from './track-row-visibility';
import { buildControlsMap, CONTROL_SELECTOR, controlPreferredName } from './ui-mirror-controls';
import { deckLoadErrors } from '$lib/player/state.svelte';
import { sampler, slotPhase } from '$lib/player/sampler/sampler-store.svelte';
import { samplerMasterBus } from '$lib/player/sampler/sampler-bus';
import { buildSamplerMirror } from '$lib/player/sampler/sampler-mirror';
import { buildClassicSamplerMirror } from '$lib/player/sampler/classic-sampler-mirror';
import { classicSampler, classicSlotPhase } from '$lib/player/sampler/classic-sampler.svelte';
import { uiPrefs } from '$lib/rb/prefs.svelte';
import { exportVariantPicks } from './variant-picks';
import { readKeyboardSelection } from '$lib/keyboard/keyboard-agent-handle';
import type { DeckId } from '$lib/rb/deck-id';
import { liveCrossfaderGainFor } from './crossfader-gain-law';
import { channelOnAirGain } from './link/link-turn';
import { roomOutputMirror, startRoomSpeakersSync } from './link/room-speakers.svelte';

/** AGENT-20: matches UI_MIRROR_SCHEMA in apps/webui/server/routes/state.py. */
export const UI_MIRROR_SCHEMA = 2;

/** `buildUiMirror` runs on the mirror publish tick, so an uncaught throw
 * here would abort the whole publish - every sibling field (decks, audio
 * health, toasts, the agent-order poll gate) goes dark, not just this one
 * integer, and every `/api/v1/commands` route starts answering 409 (see
 * `installUiMirror` below). `countVisibleTrackRows` can throw if
 * TrackTable's wrapper markup ever moves, so its failure is caged here and
 * degraded to 0 for this field alone, with a durable, non-dismissing
 * `recordPerfEvent` entry standing in for the toast that would otherwise
 * vanish in five seconds. */
function _visibleRowsCount(): number {
	try {
		return countVisibleTrackRows();
	} catch (error) {
		recordPerfEvent(
			'ui-mirror-visible-rows',
			error instanceof Error ? error.message : String(error),
			null,
			'error'
		);
		return 0;
	}
}

function _controls(): Record<string, 'available' | 'inert'> {
	return buildControlsMap(document.querySelectorAll(CONTROL_SELECTOR));
}

function _position(deck: ReturnType<typeof queryPerformanceState>['decks'][1]): {
	ms: number;
	bars_beats: string | null;
	phrase: number | null;
} {
	const beat = [...deck.beatgrid].reverse().find((row) => row.time_ms <= deck.position_ms);
	const phrase = deck.phrases.findIndex((row, index) =>
		row.start_ms <= deck.position_ms && (index === deck.phrases.length - 1 || deck.phrases[index + 1].start_ms > deck.position_ms)
	);
	if (beat === undefined) return { ms: deck.position_ms, bars_beats: null, phrase: phrase < 0 ? null : phrase + 1 };
	return {
		ms: deck.position_ms,
		bars_beats: `${Math.floor((beat.n - 1) / 4) + 1}.${((beat.n - 1) % 4) + 1}`,
		phrase: phrase < 0 ? null : phrase + 1
	};
}

function _masterClock(masterDeck: number | null): MasterClockMirror {
	const masterState = masterDeck === null ? null : getDeckState(masterDeck as DeckId);
	const masterAnlz = masterAnlzForDeck(masterState, getAnlzEntry);
	return masterClockMirror({
		masterDeck,
		result: masterClockForRows({ masterState, masterAnlz, hasTrustedBeatGrid }),
		positionMs: masterState?.position_ms ?? 0,
		pitch: masterState?.pitch ?? 1
	});
}

export function buildUiMirror(): Record<string, unknown> {
	// Runs from a timer, never a reactive read: refresh the gated signal meters
	// so mixer.headphones.signals stays current with the I/O panel closed.
	refreshHeadphoneSignals();
	const state = queryPerformanceState();
	const silence = masterSilenceState();
	// Two distinct claims (#1642): the mixer being quiet (silence.verdict) and
	// the room hearing nothing despite a fine mixer (deviceLiveness.verdict).
	// Both gate `audible`, and both get their own toast id, so a device-level
	// outage never collapses into "the mixer is quiet" in the UI mirror.
	const deviceLiveness = outputDeviceLivenessState();
	const autoPlay = readAutoPlayMirrorStatus();
	const mixer = {
		...state.mixer,
		channels: {
			1: {
				...state.mixer.channels[1],
				on_air_gain: channelOnAirGain(
					state.mixer.channels[1],
					state.mixer.crossfader,
					liveCrossfaderGainFor
				)
			},
			2: {
				...state.mixer.channels[2],
				on_air_gain: channelOnAirGain(
					state.mixer.channels[2],
					state.mixer.crossfader,
					liveCrossfaderGainFor
				)
			},
			3: {
				...state.mixer.channels[3],
				on_air_gain: channelOnAirGain(
					state.mixer.channels[3],
					state.mixer.crossfader,
					liveCrossfaderGainFor
				)
			},
			4: {
				...state.mixer.channels[4],
				on_air_gain: channelOnAirGain(
					state.mixer.channels[4],
					state.mixer.crossfader,
					liveCrossfaderGainFor
				)
			}
		}
	};
	return {
		client_open: true,
		client_id: MIRROR_CLIENT_ID,
		// SECONDSCREEN: extra shell window labels when the shell reports them.
		windows: Array.isArray(state.windows) ? state.windows : [],
		// AGENT-20: the document version. From 2 the engine refuses a publish
		// missing the autoplay_* fields; an unversioned (older) page is still
		// accepted during the release, with a logged warning and no default.
		mirror_schema: UI_MIRROR_SCHEMA,
		// AGENT-18: the engine hands the lease away from a hidden, silent tab.
		tab: { visible: document.visibilityState === 'visible' },
		published_at: new Date().toISOString(),
		// The elected master, and so the deck a Duration times against when
		// no clock is named. Without it an agent cannot resolve its own
		// beat-relative order against the grid the page will use (#1739).
		master_deck: state.master_deck,
		// The one master clock the click track draws: next beat, bar and phrase start
		// (GET /api/v1/master-clock, MCP master_clock).
		master_clock: _masterClock(state.master_deck),
		master_mode: state.master_mode,
		master_reason: state.master_reason,
		// #12280: the command status an agent reads a refusal from, text and stable code.
		last_error: state.last_error,
		last_error_code: state.last_error_code,
		// #12272: whether the hotkeys overlay is open (opendj hotkeys_overlay confirms against it).
		hotkeys_overlay_open: state.hotkeys_overlay_open,
		// LAUNCH-MON16: the launch screen (phase, level, milestones, skip) and the small boot glass after it.
		launch: launchMirrorSnapshot(),
		loading_glass: loadingGlassMirrorSnapshot(),
		start_menu: startMenuMirrorSnapshot(),
		// #15406: the Cmd K bar (open, query, mode, selected, rows, dialog), or null with no bar mounted.
		cmdk: state.cmdk,
		// #15893: where the keyboard selector ring sits ({ selected } node id), or null with no live selector.
		keyboard_selector: readKeyboardSelection(),
		transition: state.transition,
		agent_plan: readAgentPlanMirror(),
		// AGENT-48: whether the last AutoPlay Next ran the planner or the fixed loop, and why.
		auto_play_next: readAutoPlayNextMirror(),
		// AUTOPLAN-06: AutoPlay's next decision. AUTOPLAN-05: what `dj schedule` must wait for.
		autoplay_decision: readAutoPlayDecisionMirror(),
		autoplay_handoff_in_flight: autoPlayHandoffInFlight(),
		context_state: audioContextState(),
		// IOPIN-12 parity with the I/O panel notice: what djio asked for, what the
		// graph actually wired, and the stereo-fallback reason when they differ.
		output_topology: outputTopologyMirror(),
		master: { ...state.master, level: state.mixer.master, rms: silence.rms },
		xrun_sentinel: readXrunSentinelMirror(),
		mixer,
		room_output: roomOutputMirror(),
		auto_gain: state.auto_gain,
		// COLORFX-04: per deck, the color knob's effect, echo division and timing.
		color_fx: state.color_fx,
		// BEATFX-12: the beat FX unit, its division timing, release hold and last refusal.
		beat_fx: state.beat_fx,
		// Issue #10057: the taste variants, as opendj variants prints them.
		variants: state.variants,
		// Issue #15403: same dwell export payload as developer Settings JSON download (#15402).
		variant_picks_export: exportVariantPicks(uiPrefs.variant_picks, uiPrefs.variants),
		// DL-2 (#9429): app_state.layout - the resizable regions set_layout_size / reset_layout move.
		layout: state.layout,
		decks: Object.fromEntries(
			Object.entries(state.decks).map(([id, deck]) => [id, {
				// stable_id rides with title because title alone cannot answer WHICH
				// track landed: a load onto an already-loaded deck leaves a title
				// present either way, so an agent confirming a load off title
				// confirms the PREVIOUS track (#1739).
				stable_id: deck.stable_id,
				title: deck.title, artist: deck.artist, key: deck.key, bpm: deck.bpm,
				effective_bpm: deck.effective_bpm, position: _position(deck), cue_ms: deck.cue_ms, playing: deck.playing,
				// AUTOPLAY-16250: the track's length, so an agent can tell how long is left and whether it ended.
				duration_ms: deck.duration_ms,
				transport_pending: deck.transport_pending,
				is_master: deck.is_master,
				quantized_launch_armed: deck.quantized_launch_armed,
				audible:
					deck.audible &&
					silence.verdict !== 'silent-while-playing' &&
					silence.verdict !== 'output-stalled-while-rendering' &&
					deviceLiveness.verdict !== 'device-unreachable',
				presentation_clock: { trust: deck.transport_clock.source === 'audio_output' && deck.transport_clock.desired_revision === deck.transport_clock.presented_revision ? 'trusted' : 'untrusted', ...deck.transport_clock },
				loop: deck.loop,
				pending_loop_in_ms: deck.pending_loop_in_ms,
				last_loop: deck.last_loop,
				hot_cues: deck.hot_cue_slots, pitch: deck.pitch,
				// DECKUX-16907: REV, so `opendj deck <n> reverse` can confirm its toggle.
				reverse: deck.reverse_enabled,
				// AGENT-24: the tempo fader's +-percent range, so a plan can refuse a
				// beatmatch the incoming deck cannot reach.
				pitch_range: deck.pitch_range,
				sync: { mode: deck.sync_mode, enabled: deck.beat_sync_enabled }, stems: deck.stems,
				// KEYSYNC-01: KEY SYNC mode/target/status, the applied shift and the ladder per target deck.
				key_sync: { mode: deck.key_sync_mode, target: deck.key_sync_target, status: deck.key_sync_status, shift_semitones: deck.key_shift_semitones, options: deck.key_options },
				phrases: deck.phrases,
				// PADFX-11718: the pad bank the deck shows and each mode's selectability.
				pad_mode: deck.pad_mode,
				// MIXUX-15649: Fader Start on this channel.
				fader_start: deck.fader_start,
				// PLAY-18: the deck's last stop and its cause; user_pause is true only
				// when a person stopped it. The engine logs each new one on ingest.
				last_stop: readLastDeckStop(deck.deck_id),
				load_error: deckLoadErrors[Number(id) as DeckId] ?? null,
				command_error: deck.command_error,
				command_error_code: deck.command_error_code
			}])
		),
		browser: {
			playlist: state.browser.active_playlist,
			search: state.browser.search,
			sort: state.browser.sort,
			selected_row: state.browser.selected_row,
			visible_rows_count: _visibleRowsCount(),
			// Observe `browser.load.complete` to wait for a whole list.
			load: state.browser.load,
			// Issue #10043: the mounted pane's Track Filter bar state, null with no track table.
			filter: state.browser.filter
		},
		toasts: [
			...toasts.map((toast) => ({ id: toast.logId, kind: toast.kind, message: toast.message })),
			...(silence.verdict === 'silent-while-playing' ? [{ id: 'silent-while-playing' }] : []),
			...(silence.verdict === 'output-stalled-while-rendering'
				? [{ id: 'output-stalled-while-rendering' }]
				: []),
			...(deviceLiveness.verdict === 'device-unreachable' ? [{ id: 'output-device-unreachable' }] : [])
		],
		// AGENT-02 parity for audio health, and the durable half of the toast
		// problem below. `toasts` above is the LIVE store: entries dismiss after
		// about five seconds while this publishes every second, so a fault is
		// unreadable moments later. On Thu 10 Sep 2026 the operator watched
		// several audio errors on screen while this document published
		// `toasts: []`, and the output-health bar he could see at
		// `TopBar.svelte:605` was mirrored nowhere at all. `audio_health` carries
		// that same bar's reading plus the DURABLE fault ring, so the next
		// outage is still legible to an agent long after the toasts are gone.
		// HEALTH-16486: every bottom-bar status dot's state, word and reason.
		status_dots: readStatusDotsMirror(),
		audio_health: buildAudioHealthMirror({
			snapshot: audioOutputHealth.snapshot,
			rms: silence.rms,
			rmsAgeMs: silence.at_ms === null ? null : Date.now() - silence.at_ms,
			silenceVerdict: silence.verdict,
			events: readPerfEvents(),
			nowMs: Date.now()
		}),
		// PLAY-08: agent-native parity for the stall banner. An agent driving a
		// set reads why AutoPlay stopped from the same object a person reads
		// off the screen, rather than having to catch a five-second toast.
		autoplay_stall: readAutoPlayStall(),
		// AUTOPLAY-16250: the last fallback, its rung and why; GET /api/v1/dj/autoplay-health reads it.
		autoplay_fallback: readAutoPlayFallback(),
		// AGENT-20: whether AutoPlay is on, and whether it would hand off right
		// now (with the reason when it would not). The server requires these
		// three from any publisher declaring mirror_schema 2.
		autoplay_enabled: autoPlay.autoplay_enabled,
		autoplay_armed: autoPlay.autoplay_armed,
		autoplay_disarm_reason: autoPlay.autoplay_disarm_reason,
		// DECKCTL-6235: the AU switch, which `opendj deck_autocue` confirms against.
		deck_autocue: state.ui.deck_autocue,
		// #14912: the edge sampler reveal mode, which `opendj sampler_reveal` confirms against.
		sampler_reveal: state.ui.sampler_reveal,
		// #15164: the OJ panel as a person sees it: open, its notice, the conversation and
		// any held action, so `opendj dj state` and agents read what OJ said and did.
		oj: state.oj,
		open_overlays: [...document.querySelectorAll('[role="dialog"], .overlay, .modal')].map((element, index) =>
			controlPreferredName(element, index)
		),
		// SAMPLER: edge sampler state for agent parity (spec 10); a pass over the slots, no per-frame work.
		sampler: buildSamplerMirror(sampler, uiPrefs.sampler_enabled, slotPhase, samplerMasterBus.level()),
		// SAMPLER #9991: the classic unit's bank, pad page, master gain and the eight pads it plays.
		sampler_unit: buildClassicSamplerMirror(classicSampler, classicSlotPhase),
		controls: _controls()
	};
}

function _anyDeckPlaying(): boolean {
	return Object.values(queryPerformanceState().decks).some((deck) => deck.playing);
}

export function installUiMirror(leadership: TabLeadership): () => Promise<void> {
	return uiMirrorOwner.install('performance', () => startUiMirror(leadership));
}

function startUiMirror(leadership: TabLeadership): () => Promise<void> {
	// The engine only knows a performance page is open once it has ACCEPTED a
	// mirror publish, and every /api/v1/commands route answers 409 until then.
	// `mirror.isRegistered()` is that precondition, read by the order poll:
	// without it the poll races its own first publish, loses, and the browser
	// logs the 409 as a console error that no catch block can take back.
	//
	// AGENT-18: only the LEADER tab publishes or claims orders. A follower is
	// silent toward the engine, so it can neither overwrite the playing tab's
	// state nor execute an order the operator's tab should run.
	let lastPublishAtMs: number | null = null;
	// What the page saw between publishes, so a stall names its likely cause.
	const gapTracker = createMirrorGapTracker({
		now: () => performance.now(),
		isHidden: () => document.visibilityState === 'hidden',
		onVisibilityChange: (listener) => {
			document.addEventListener('visibilitychange', listener);
			return () => document.removeEventListener('visibilitychange', listener);
		},
		observeLongTasks: browserLongTaskObserver
	});
	const mirror = createLeasedMirrorPublisher({
		leadership,
		clientId: MIRROR_CLIENT_ID,
		build: buildUiMirror,
		isPlaying: _anyDeckPlaying,
		isVisible: () => document.visibilityState === 'visible',
		beforePublish: (nowMs) => {
			const evidence = gapTracker.take();
			if (
				lastPublishAtMs !== null &&
				classifyMirrorPublishGap(nowMs - lastPublishAtMs) === 'stall'
			) {
				recordPerfEvent(
					'mirror-stall',
					mirrorStallMessage(nowMs - lastPublishAtMs, evidence),
					null,
					// warn, not error: a stall is local diagnosis (OBS-08). Only error rows
					// escalate to client-errors, so this keeps it out of the sink.
					'warn'
				);
			}
			lastPublishAtMs = nowMs;
		}
	});
	let lastRole = leadership.snapshot().role;
	const unsubscribeLeadership = leadership.subscribe((snapshot) => {
		// Publish at once on BECOMING leader only; a confirmation notice is not a new role.
		if (snapshot.role === 'leader' && lastRole !== 'leader') mirror.publish();
		lastRole = snapshot.role;
	});
	const releaseRoomSpeakers = startRoomSpeakersSync();
	mirror.publish();
	const stopPublishTicker = startMirrorPublishTicker(mirror.publish);
	// The operator's latest touch makes this the operator's tab (see the claim rules).
	const noteGesture = (): void => mirror.noteGesture();
	window.addEventListener('pointerdown', noteGesture, { capture: true, passive: true });
	window.addEventListener('keydown', noteGesture, { capture: true, passive: true });
	const uninstallOrderPoll = installAgentOrderPoll(mirror, mirror.publish, MIRROR_CLIENT_ID);
	// A follower never published, so it has nothing to close; deleting would
	// blank the leader's live mirror under it.
	const closeMirrorIfLeader = (): Promise<void> => {
		if (!leadership.isLeader()) return Promise.resolve();
		return fetch(MIRROR_PATH, {
			method: 'DELETE',
			keepalive: true,
			headers: { 'x-opendj-client-id': MIRROR_CLIENT_ID }
		})
			.then(releaseBody)
			.catch(() => {});
	};
	// Closing a TAB never runs the route's unmount, so without this the lease
	// outlives the closed leader by up to its 10 s TTL and the next tab waits.
	const pagehide = (): void => {
		void uninstall();
	};
	window.addEventListener('pagehide', pagehide);
	let uninstallPromise: Promise<void> | null = null;
	const uninstall = (): Promise<void> => {
		if (uninstallPromise !== null) return uninstallPromise;
		// Order matters: drop the registration and stop the poll BEFORE the mirror
		// is deleted, so teardown never leaves a poll asking about a page the
		// engine has just been told is gone.
		window.removeEventListener('pagehide', pagehide);
		window.removeEventListener('pointerdown', noteGesture, { capture: true });
		window.removeEventListener('keydown', noteGesture, { capture: true });
		const mirrorStopped = mirror.stop();
		stopPublishTicker();
		unsubscribeLeadership();
		gapTracker.dispose();
		// The plan runner's cancel of an armed launch goes through this page's registration, so the mirror is
		// closed and leadership handed over only once the runner has settled.
		uninstallPromise = Promise.all([uninstallOrderPoll(), mirrorStopped])
			.then(() => undefined)
			.finally(() => {
				releaseRoomSpeakers();
				return closeMirrorIfLeader();
			});
		return uninstallPromise;
	};
	return uninstall;
}
