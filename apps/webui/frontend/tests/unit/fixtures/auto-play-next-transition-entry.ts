/**
 * Shared-graph entry for AutoPlay Next transition + fader regression tests.
 */
export { deckStates, engine, getDeckState, peekDeckFaderGain } from '$lib/rb/audio-engine.svelte';
export { deckRollQueryFields as deckRollQuery } from '$lib/rb/deck-roll-commands';
export { deckSlipHoldQueryFields as deckSlipHoldQuery } from '$lib/rb/deck-slip-hold';
export {
	dispatchPerformanceCommand,
	installPerformanceBrowserIpc
} from '$lib/rb/performance-ipc.svelte';
export {
	armAutoPlayNext,
	autoPlayNextState,
	cancelAutoPlayNext
} from '$lib/rb/auto-play-next.svelte';
