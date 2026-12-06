/**
 * Shared-graph entry for practice-stems-first-use.test.mjs (PERFMODE-17229).
 *
 * One bundle holds the REAL engine, the REAL stem routing it binds and the REAL stem decode
 * policy, so the deferral the routing records is the one the engine's controls read.
 */
export { deckStates, engine, upgradeDeckStemsForTest } from '$lib/rb/audio-engine.svelte';
export {
	_deferredStemsWaiting,
	_useDeferredStems,
	planStemCommandWaitsForFirstUse,
	setStemRoutingEngineContext
} from '$lib/rb/audio-engine-stem-routing';
export { hydrateFirstUseStems, stemsWaitForFirstUse } from '$lib/rb/stem-decode-policy';
export { createDefaultStemControls } from '$lib/rb/stem-graph';
