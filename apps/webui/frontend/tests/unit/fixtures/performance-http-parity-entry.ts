/** Issue #12958: one bundled graph for UI dispatch, agent-order execution, and ui-mirror. */
export { executeAgentOrder } from '$lib/rb/agent-orders';
export { buildUiMirror } from '$lib/rb/ui-mirror';
export {
	dispatchPerformanceCommand,
	installPerformanceBrowserIpc,
	queryPerformanceState
} from '$lib/rb/performance-ipc.svelte';