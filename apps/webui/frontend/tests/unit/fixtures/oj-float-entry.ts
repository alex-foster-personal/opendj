/** The production command graph plus OJ's shared view state from the SAME bundle (OJ-MON16),
 * so `oj_view` and `oj_place` reach the state the test reads. */
export {
	dispatchPerformanceCommand,
	installPerformanceBrowserIpc,
	queryPerformanceState
} from '$lib/rb/performance-ipc.svelte';
export {
	OJ_PLACES_STORAGE_KEY,
	loadOjPlaces,
	ojSidebar,
	reportOjActivity,
	setOjSidebarOpen,
	setOjView,
	toggleOjSidebar
} from '$lib/assistant/oj-sidebar.svelte';
