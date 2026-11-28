import type { PerformanceCommand, PerformanceState } from '$lib/rb/performance-ipc-types';

/** Synthesized dependency fixtures: the real adapter remains the subject under test. */
type ToastRecord = { message: string; type: 'error' };

let rejection = new Error('hot-cue test dispatcher was not configured');
const dispatchedCommands: PerformanceCommand[] = [];
const recordedToasts: ToastRecord[] = [];

export async function dispatchPerformanceCommand(
	command: PerformanceCommand
): Promise<PerformanceState> {
	dispatchedCommands.push(structuredClone(command));
	throw rejection;
}

export function pushToast(message: string, type: 'error'): void {
	recordedToasts.push({ message, type });
}

export function resetStubs(nextRejection: Error): void {
	rejection = nextRejection;
	dispatchedCommands.length = 0;
	recordedToasts.length = 0;
}

export function getDispatchedCommands(): readonly PerformanceCommand[] {
	return dispatchedCommands;
}

export function getRecordedToasts(): readonly ToastRecord[] {
	return recordedToasts;
}
