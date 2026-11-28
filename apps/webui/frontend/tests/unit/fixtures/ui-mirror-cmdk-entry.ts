/**
 * Shared-graph entry for the UI mirror's Cmd K projection test (#15406).
 *
 * `loadTypeScriptModule` bundles each entry independently, so the adapter
 * registry and `buildUiMirror` must come from one bundle; registering on a
 * separate copy of performance state would not reach the mirror.
 */
export { buildUiMirror } from '$lib/rb/ui-mirror';
export { registerCmdkAdapter } from '$lib/rb/performance-ipc.svelte';
