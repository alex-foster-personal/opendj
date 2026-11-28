/** The production command graph plus the OJ panel registry from the SAME bundle (#15164),
 * so a registered fake panel is the one `oj_send` reaches. */
export {
	dispatchPerformanceCommand,
	installPerformanceBrowserIpc,
	queryPerformanceState
} from '$lib/rb/performance-ipc.svelte';
export {
	OJ_PLACES_STORAGE_KEY,
	clampOjPanelWidth,
	loadOjPlaces,
	ojSidebar,
	registerOjPanel,
	setOjPanel,
	setOjSidebarOpen
} from '$lib/assistant/oj-sidebar.svelte';
