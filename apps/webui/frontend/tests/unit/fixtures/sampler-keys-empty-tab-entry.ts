/**
 * One bundle for the empty-tab digit test (#14906): the real hotkey listener,
 * the sampler store it reads and the deck state the hot cue key checks, plus
 * the recorded command boundary from the remount stub (aliased by the test).
 */
export { installPerformanceHotkeys } from '$lib/rb/performance-hotkeys';
export { sampler } from '$lib/player/sampler/sampler-store.svelte';
export { getDeckState } from '$lib/player/state.svelte';
export { setSamplerEnabledPref } from '$lib/rb/prefs.svelte';
export { sent } from './performance-hotkeys-remount-stub-ipc';
