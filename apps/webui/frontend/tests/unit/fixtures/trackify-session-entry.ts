/**
 * Shared-graph entry for the Trackify (Player view) session test
 * (trackify-session.test.mjs, PERFMODE-16543). The session plays through the
 * shared light player; the test spies on that player and on the engine to
 * prove Player never builds or disposes a deck graph.
 */
export { deckStates, engine } from '$lib/rb/audio-engine.svelte';
export { uiPrefs } from '$lib/rb/prefs.svelte';
export { e2ePrimeTrackifyFeed } from '$lib/rb/trackify-feed.svelte';
export { leaveGig, resetGigEngineParkForTest } from '$lib/rb/gig-engine-park';
export { libraryPreview, lightPlayer } from '$lib/player/light-player.svelte';
export { readPlayerDeck, trackifyLightDeckPort } from '$lib/player/player-deck.svelte';
export { installTrackifySession } from '$lib/rb/trackify-session.svelte';
