/**
 * Plain-word hover text for the top bar JOBS button (F7, Mon 16 Nov 2026).
 *
 * A DJ reads what is happening in the background, never the transport behind
 * it. Kind names come from job-labels, so the words match the jobs drawer.
 */
import { jobDisplayLabel, type JobLabelInput } from './job-labels';

export type JobsTooltipInput = JobLabelInput & { status: string };

const ACTIVE_STATUSES: readonly string[] = ['queued', 'running', 'cancelling'];

//-----------------------------------------------------------------------------
export function jobsTooltipText(jobs: readonly JobsTooltipInput[]): string {
	const active = jobs.filter((job) => ACTIVE_STATUSES.includes(job.status));
	if (active.length === 0) return 'No background work running. Click to see recent work.';
	const labels = [...new Set(active.map((job) => jobDisplayLabel(job).toLowerCase()))];
	return `Background work: ${active.length} in progress (${labels.join(', ')}). Click for details.`;
}
