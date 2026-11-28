/**
 * Shared-graph entry for UI mirror browser projection tests.
 *
 * `loadTypeScriptModule` bundles each entry independently, so loading IPC and
 * mirror as separate entries would give two unrelated copies of performance
 * state; adapter registration on one copy would not affect `buildUiMirror`.
 */
export { buildUiMirror } from '$lib/rb/ui-mirror';
export {
	registerPerformanceBrowserAdapter,
	installPerformanceBrowserIpc,
	queryPerformanceState
} from '$lib/rb/performance-ipc.svelte';
export { deckStates, mixerState } from '$lib/player/state.svelte';
export { installUiMirror } from '$lib/rb/ui-mirror';
export {
	roomOutputMirror,
	roomSpeakers,
	roomSpeakersPollHome,
	startRoomSpeakersSync
} from '$lib/rb/link/room-speakers.svelte';
export { setCrossfaderCurveLaw, liveCrossfaderGainFor } from '$lib/rb/crossfader-gain-law';
