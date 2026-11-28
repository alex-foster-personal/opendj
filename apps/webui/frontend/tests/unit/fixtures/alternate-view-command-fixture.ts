// Deliberately synthesized structural fixture for the view dispatcher audit.
// It is read by the unit test only; it is never installed or sent to a backend.
import { runPerformanceCommandFromUi } from '$lib/rb/performance-ipc.svelte';
import type { PerformanceCommand } from '$lib/rb/performance-ipc.svelte';

export function runFixtureViewAction(command: PerformanceCommand): Promise<unknown> {
	return runPerformanceCommandFromUi(command);
}
