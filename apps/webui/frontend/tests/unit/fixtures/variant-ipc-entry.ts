// One bundle for the variant bus test (issue #10057): the dispatcher, the prefs and the registry.
export * as ipc from '$lib/rb/performance-ipc.svelte';
export * as variants from '$lib/rb/variant-ipc';
export * as prefs from '$lib/rb/prefs.svelte';
export * as rust from '$lib/audio-engine/rust-mode.svelte';
export { VARIANT_REGISTRY } from '$lib/settings/variant-setting';
