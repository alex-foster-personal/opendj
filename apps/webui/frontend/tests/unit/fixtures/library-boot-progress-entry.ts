/**
 * Shared-graph entry for the library boot progress test (#15949).
 *
 * `loadTypeScriptModule` bundles each entry independently, so the hydration module
 * and the progress state it writes must come from one bundle.
 */
export {
	resetLibraryBootHydrationForTests,
	setFetchBootPlaylistsForTests,
	setFetchBootTracksPageForTests,
	setLoadBootIndexForTests,
	setPrefsHydratorForTests,
	startLibraryBootHydration
} from '$lib/rb/library-boot-hydration';
export { libraryBootProgress, showsLibraryLoadingNote } from '$lib/rb/library-boot-progress.svelte';
