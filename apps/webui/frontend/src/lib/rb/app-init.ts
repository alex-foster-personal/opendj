/**
 * Instruments that must run exactly once per page load.
 *
 * These live here rather than inline in +layout.svelte so they are unit
 * testable. That is not decoration: installPerfEventLogGlobal() was
 * exported and never called by anything in production, so
 * window.__mdtPerfLog did not exist at runtime and the e2e latency floor
 * in tests/e2e/performance-controls.spec.ts failed with "the latency
 * instrument is missing". A unit test on the installer could not catch
 * that, because the installer was fine; nobody ran it. A test on THIS
 * module can, and does.
 */

import { startAutoGainSync } from '$lib/rb/auto-gain.svelte';
import { bootScheduler, type BootScheduler } from './boot-scheduler';
import { applyExplicitPerfTierPref, fetchPerfTier } from './perf-tier-client';
import {
	kernelPressureIsElevated,
	pressureIsElevated,
	readMachinePressure,
	startMachinePressurePolling,
	subscribeMachinePressure
} from './machine-pressure';
import { installPerfEventLogGlobal } from './perf-event-log';
import {
	armCloudsyncSchedulerShed,
	resumeCloudsyncSchedulerOwedJob
} from './cloudsync-scheduler-shed';
import { anyDeckPlaying, startBackgroundDemandShed } from './playing-gate';
import { setLiveTransportProbe } from '$lib/client-error-reporting';
import {
	resumeAudioPrefetchOwedPump,
	setAudioPrefetchShedRequest
} from './audio-prefetch-cache.svelte';
import { applyAllCaps } from '$lib/rb/cache-caps-registry';
import { armPrefetchPressureCapScaling } from './prefetch-pressure-caps';
import { resumeEagerStemDecodeOwedJob, setEagerStemDecodeShed } from './stem-decode-shed';
import {
	resumeAnlzPrefetchOwedFetch,
	setAnlzPrefetchShedRequest
} from '$lib/components/rb/wave/anlz-cache.svelte';
import { installReloadCountdown } from './reload-countdown';
import { readXrunSessionCounter } from './xrun-sentinel';
import { pushToast } from '$lib/stores.svelte';
import { setMidiLoadFailureReporter } from '$lib/settings/midi-load-failure-reporter';
import { installSettingSaveErrorSink } from '$lib/settings/setting-save-errors';
import { startClientPerformanceSampling } from './client-performance-samples';
import { startUsageHeartbeat } from './usage-heartbeat';
import {
	DECK_IDS,
	deckAudioClockPositionMs,
	deckMasterBusGain,
	deckMixBuffer,
	deckStates,
	pitchRanges
} from '$lib/rb/audio-engine.svelte';
import { armLiveHandlesProbe, type StorageLike } from '$lib/rb/frame-probe-flag';
import { deckStemEnvelopes } from '$lib/rb/audio-engine-silence-probes';
import { silenceSourceDeckSnap } from '$lib/rb/silence-source-snap';
import { everyStemPartSilent } from '$lib/sets/deck-audibility';
import { mixerState } from '$lib/player/state.svelte';
import {
	getAutoPlayPlaylist,
	pickNextStableId,
	tempoBoundsFromPitchRange,
	autoPlayEnforcesOrder
} from '$lib/rb/auto-play';
import { uiPrefs } from '$lib/rb/prefs.svelte';
import {
	setSilenceDropoutContextReader,
	setSilenceDropoutHandler,
	setSilenceSourceReader
} from '$lib/rb/master-silence-report';
import { readAutoPlayHandoffInFlight } from '$lib/rb/auto-play.svelte';
import { setUnexpectedPauseAutoPlayReader } from '$lib/rb/unexpected-pause-report';
import { handleSilenceDropoutPlan } from '$lib/rb/silence-dropout-act';
import type { SilenceDropoutDeckSnap } from '$lib/rb/silence-dropout';
import type { DeckId } from '$lib/rb/deck-slots';
import type { SilenceSourceDeckSnap } from '$lib/rb/silence-source-pcm';

function _readSilenceDropoutDecks(): readonly SilenceDropoutDeckSnap[] {
	return DECK_IDS.map((id: DeckId) => {
		const deck = deckStates[id];
		return {
			id,
			playing: deck.playing,
			audible: deck.audible,
			bpm: deck.bpm,
			beat_sync_enabled: deck.beat_sync_enabled,
			sync_mode: deck.sync_mode,
			sync_error: deck.sync_error,
			processor_error: deck.processor_error,
			is_master: deck.is_master
		};
	});
}

/** Source PCM (or, for a stem graph, per-part envelopes) at each deck's
 * audio-clock playhead and its gain to the master bus, for the master silence
 * watchdog's source gate (issue #4030, AUDIOLIVE-17). Called only on
 * master-quiet samples. A ready stem bundle with every part gained to zero
 * reads as zero master-path gain even when the fader is up. */
function readSilenceSourceDeckSnaps(): readonly SilenceSourceDeckSnap[] {
	return DECK_IDS.map((id: DeckId) => {
		const snap = silenceSourceDeckSnap({
			id,
			deck: deckStates[id],
			channel: mixerState.channels[id],
			crossfader: mixerState.crossfader,
			master: mixerState.master,
			buffer: deckMixBuffer(id),
			position_sec: deckAudioClockPositionMs(id) / 1000,
			stem_envelopes: deckStemEnvelopes(id)
		});
		if (everyStemPartSilent(deckStates[id])) {
			return { ...snap, master_path_gain: 0 };
		}
		// The engine's own commanded path gain: auto gain for THIS deck, the
		// calibrated master ceiling and any ?extroute= routing, which the mixer
		// state alone does not carry, so the predictor expects what the bus plays.
		return { ...snap, master_path_gain: deckMasterBusGain(id) };
	});
}

function _hasPlayableAutoPlayNext(): boolean {
	if (!uiPrefs.auto_play_enabled) return false;
	const master = DECK_IDS.find(
		(id) => deckStates[id].is_master && deckStates[id].stable_id !== null
	);
	if (master === undefined) return false;
	const follower = DECK_IDS.find((id) => id !== master && deckStates[id].stable_id === null);
	const bounds = tempoBoundsFromPitchRange(pitchRanges[follower ?? master]);
	const source = deckStates[master];
	if (source.stable_id === null) return false;
	return (
		pickNextStableId({
			playlist: getAutoPlayPlaylist(),
			current_stable_id: source.stable_id,
			current_key: source.key,
			current_bpm: source.bpm,
			exclude_ids: new Set<string>(),
			played_ids: new Set<string>(),
			enforce_play_order: autoPlayEnforcesOrder(uiPrefs),
			min_tempo_ratio: bounds.min,
			max_tempo_ratio: bounds.max,
			maximize_reach: !autoPlayEnforcesOrder(uiPrefs) && uiPrefs.auto_play_maximize_reach
		}) !== null
	);
}

let _xrunsAtPrevious = 0;

/** The settings MIDI toggle's load-failure toast (CHROME-07), wired into
 * settings/apply.ts at boot so that module stays off stores.svelte. */
export function toastMidiLoadFailure(exc: unknown): void {
	pushToast('MIDI could not load, so it stays off', 'error', undefined, exc);
}

/** Shared AutoPlay armed read for boot instruments and unit suites (issue #11216). */
export function readAutoPlayArmedFromUiPrefs(): boolean {
	return uiPrefs.auto_play_enabled;
}

/**
 * Start the page-lifetime instruments. Returns the teardown, which the
 * caller owns (the root layout hands it back from onMount).
 *
 * The scheduler is a parameter so the unit suite can drive the boot window
 * by hand instead of waiting BOOT_QUIET_MS of real time. Production passes
 * nothing and gets the page's one scheduler.
 */
export function startAppInstruments(scheduler: BootScheduler = bootScheduler): () => void {
	// PERF-LEAK-11789: opt-in live handles probe, armed first so the handles the
	// instruments below create are counted. Off, its module never loads.
	let stopLiveHandles: (() => void) | null = null;
	let instrumentsStopped = false;
	if (typeof window !== 'undefined') {
		void armLiveHandlesProbe(window.location?.search ?? '', liveProbeStorage()).then((stop) => {
			if (instrumentsStopped) stop?.();
			else stopLiveHandles = stop;
		});
	}
	installPerfEventLogGlobal();
	setMidiLoadFailureReporter(toastMidiLoadFailure);
	// A settings write that failed on disk shows as an error toast (PR #4014).
	installSettingSaveErrorSink((message, cause) => pushToast(message, 'error', undefined, cause));
	// Every client error from here on carries the page's own transport read,
	// so the engine can hold the Sentry forward while a deck is live. Wired
	// here rather than in client-error-reporting because that module boots
	// before the audio engine and must not import it.
	setLiveTransportProbe(anyDeckPlaying);
	if (uiPrefs.perf_tier !== 'auto') {
		applyExplicitPerfTierPref(uiPrefs.perf_tier);
	}
	scheduler.defer('perf-tier:fetch', () => fetchPerfTier());
	// AUTOGAIN-05: follow the auto_gain pref and user offsets set elsewhere (CLI, Settings).
	scheduler.defer('auto-gain:sync', () => startAutoGainSync());
	// Diagnostics consent (OBS-05) and, after acceptance, session replay
	// (OBS-06). Deferred like every other boot request, and gated on the same
	// live-transport read as error reporting so a replay never records a mix.
	// The module is imported inside the deferred task on purpose: it is not
	// on the first-paint path, and a static import would charge it (and the
	// dialog) to the library page's bundle budget.
	let stopTelemetryConsent: (() => void) | null = null;
	let stopVariantPickDwell: (() => void) | null = null;
	scheduler.defer('telemetry-consent:fetch', () =>
		Promise.all([
			import('$lib/telemetry-consent'),
			import('$lib/rb/live-transport-watch.svelte'),
			import('$lib/rb/variant-picks'),
			import('$lib/rb/variant-prefs')
		]).then(([consent, watch, picks, variantPrefs]) => {
			stopTelemetryConsent = consent.bootTelemetryConsent({
				isLive: anyDeckPlaying,
				// Stops a replay in the microtask a deck goes live, ahead of any
				// flush timer; the poll inside is only the fallback.
				watchLive: watch.watchLiveTransport
			});
			variantPrefs.installVariantPickPlayingGate(anyDeckPlaying);
			stopVariantPickDwell = picks.bootVariantPickDwell(watch.watchLiveTransport);
		})
	);
	const stopBootScheduler = scheduler.start();
	const stopUsageHeartbeat = startUsageHeartbeat(scheduler);
	const stopReloadCountdown = installReloadCountdown();
	const stopMachinePressurePolling = startMachinePressurePolling(scheduler);
	const stopClientPerformanceSampling = startClientPerformanceSampling(scheduler);
	let stopCloudsyncSchedulerShed: (() => void) | undefined;
	const stopBackgroundDemandShed = startBackgroundDemandShed({
		isPlaying: anyDeckPlaying,
		pressureElevated: () => pressureIsElevated(readMachinePressure()),
		readXruns: () => readXrunSessionCounter().xruns,
		notify: (suggestion) => pushToast(suggestion.message, 'warn'),
		jobs: [
			{ id: 'cloudsync-scheduler', run: resumeCloudsyncSchedulerOwedJob },
			{ id: 'audio-prefetch-cache-caps', run: resumeAudioPrefetchOwedPump },
			{ id: 'eager-stem-decode', run: resumeEagerStemDecodeOwedJob },
			{ id: 'waveform-detail-bands', run: resumeAnlzPrefetchOwedFetch }
		],
		onShed: (shed) => {
			stopCloudsyncSchedulerShed = armCloudsyncSchedulerShed(
				shed,
				() => readXrunSessionCounter().xruns
			);
			setAudioPrefetchShedRequest((id) => shed.request(id));
			setEagerStemDecodeShed(
				shed,
				() => kernelPressureIsElevated(readMachinePressure()),
				anyDeckPlaying
			);
			setAnlzPrefetchShedRequest((id) => shed.request(id));
		}
	});
	const stopPrefetchPressureCapScaling = armPrefetchPressureCapScaling({
		isPlaying: anyDeckPlaying,
		pressureElevated: () => pressureIsElevated(readMachinePressure()),
		readXruns: () => readXrunSessionCounter().xruns,
		// Every registered cache re-evicts on each pressure step, so a cache
		// added later cannot miss the closed loop.
		applyCaps: applyAllCaps,
		subscribe: subscribeMachinePressure
	});
	_xrunsAtPrevious = readXrunSessionCounter().xruns;
	setSilenceDropoutHandler(handleSilenceDropoutPlan);
	setUnexpectedPauseAutoPlayReader(() => ({
		armed: readAutoPlayArmedFromUiPrefs(),
		handoff_in_flight: readAutoPlayHandoffInFlight()
	}));
	setSilenceDropoutContextReader(() => {
		const xruns = readXrunSessionCounter().xruns;
		const ctx = {
			decks: _readSilenceDropoutDecks(),
			autoplay_enabled: readAutoPlayArmedFromUiPrefs(),
			has_playable_next: _hasPlayableAutoPlayNext(),
			xruns,
			xruns_at_previous: _xrunsAtPrevious
		};
		_xrunsAtPrevious = xruns;
		return ctx;
	});
	setSilenceSourceReader(readSilenceSourceDeckSnaps);

	return () => {
		stopTelemetryConsent?.();
		stopVariantPickDwell?.();
		setLiveTransportProbe(null);
		setMidiLoadFailureReporter(null);
		setSilenceDropoutHandler(null);
		setUnexpectedPauseAutoPlayReader(null);
		setSilenceDropoutContextReader(null);
		setSilenceSourceReader(null);
		setAudioPrefetchShedRequest(null);
		setEagerStemDecodeShed(null);
		setAnlzPrefetchShedRequest(null);
		stopPrefetchPressureCapScaling();
		stopCloudsyncSchedulerShed?.();
		stopBackgroundDemandShed();
		stopMachinePressurePolling();
		stopClientPerformanceSampling();
		stopReloadCountdown();
		stopUsageHeartbeat();
		stopBootScheduler();
		instrumentsStopped = true;
		stopLiveHandles?.();
	};
}

function liveProbeStorage(): StorageLike | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}
