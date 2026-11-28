/**
 * One graph for the sampler_reveal command test (#14912): the bus, the published ui-mirror
 * and the prefs they both read, so a command and the mirror see the same uiPrefs.
 */
export { buildUiMirror } from '$lib/rb/ui-mirror';
export {
	dispatchPerformanceCommand,
	installPerformanceBrowserIpc,
	queryPerformanceState
} from '$lib/rb/performance-ipc.svelte';
export { uiPrefs } from '$lib/rb/prefs.svelte';
