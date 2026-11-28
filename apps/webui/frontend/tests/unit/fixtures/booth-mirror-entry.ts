/** The shared booth mirror bound to the PRODUCTION engine and performance-ipc, in one bundle, so
 * a test proves the gate and the applier act on the same engine instance a click reaches. */
export { deckStates, mixerState } from '$lib/rb/audio-engine.svelte';
export { setDeckTempoOffset } from '$lib/rb/engine-tempo-trim';
export {
	dispatchBoothAppliedCommand,
	dispatchPerformanceCommand,
	installPerformanceBoothGate,
	installPerformanceBrowserIpc,
	runPerformanceCommandFromUi
} from '$lib/rb/performance-ipc.svelte';
export {
	boothMasterOutDefault,
	boothMirrorRefusals,
	boothMirrorSnapshot,
	boothOpDecks,
	installBoothMirror
} from '$lib/rb/link/booth/booth-mirror.svelte';
