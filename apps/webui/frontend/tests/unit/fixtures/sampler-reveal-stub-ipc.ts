/**
 * performance-ipc for the reveal key test (#14912): records each UI command, and runs
 * `tech_mode_opt_reveal` through the real tech-mode setter the bus handler calls, so the
 * test reads the tech reveal state without a command session. Imported by relative path
 * so the test's alias does not loop back here.
 */
import { setOptReveal } from '../../../src/lib/rb/technically-working.svelte';

export * from '../../../src/lib/rb/performance-ipc.svelte';

export type StubCommand = { type: string; [key: string]: unknown };

export const sent: StubCommand[] = [];

/** Record the command; apply the Option reveal as the bus does; answer ok. */
export async function runPerformanceCommandFromUi(command: StubCommand): Promise<{ ok: true }> {
	sent.push({ ...command });
	if (command.type === 'tech_mode_opt_reveal') setOptReveal(command.revealed === true);
	return { ok: true };
}
