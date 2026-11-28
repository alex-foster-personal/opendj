/**
 * Shared-graph entry point for rust-mode.test.mjs and rust-sync.test.mjs.
 *
 * loadTypeScriptModule bundles each entry on its own, so loading rust-mode and
 * the player state as two entries would give two `deckStates`: the test would
 * read a store the module never wrote. One entry, one bundle, one store. The
 * mode's lazily loaded modules land in the same bundle.
 */
export * from '$lib/audio-engine/rust-mode.svelte';
export * from '$lib/audio-engine/rust-engine';
export * from '$lib/audio-engine/rust-transport';
export { link, loadFences } from '$lib/audio-engine/rust-link';
export { deckStates, mixerState, pitchRanges } from '$lib/player/state.svelte';
export { uiPrefs, setEqVoicing } from '$lib/rb/prefs.svelte';
export {
	clearWaveGains,
	paintBandGains,
	parseWaveGains,
	registerWebAudioWaveGainSource,
	setDeckWaveGains,
	waveEqGains,
	waveEqSource
} from '$lib/rb/wave-eq-gains.svelte';
export { lateJumpPositionMs, SYNC_LEAD_SEC } from '$lib/audio-engine/rust-sync';
export { readPerfEvents, resetPerfEventLog } from '$lib/rb/perf-event-log';
export { writeTrackLoadReset } from '$lib/rb/track-load-reset';
export { masterSilenceState, resetMasterSilenceWatch } from '$lib/rb/master-silence-report';
