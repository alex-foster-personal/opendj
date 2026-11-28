/** OJ duties (OJ-16261b): what OJ keeps watching after a reply, such as a set it runs.
 * Same routes as `opendj oj duties` and MCP `assistant_duties`. */
import { API_BASE } from '$lib/api/base';

export const DUTIES_PATH = '/api/v1/assistant/duties';
export const PLAN_PATH = '/api/v1/assistant/plan';

/** OJ-16261: the plan OJ keeps for the task in hand. */
export interface OjPlanStep {
	id: number;
	text: string;
	state: 'pending' | 'in_progress' | 'done' | 'skipped' | 'failed';
	note: string | null;
}

export interface OjPlan {
	title: string | null;
	steps: OjPlanStep[];
}

export async function getPlan(signal: AbortSignal): Promise<OjPlan> {
	const response = await fetch(`${API_BASE}${PLAN_PATH}`, { signal });
	return answer<OjPlan>(response, 'GET plan');
}

export interface OjDuty {
	id: string;
	kind: 'run_set';
	title: string;
	state: 'live' | 'ended' | 'cancelled';
	line: string;
	last_check_at: string | null;
	watch_only: boolean;
	actions: number;
}

async function answer<T>(response: Response, what: string): Promise<T> {
	if (!response.ok) throw new Error(`${what} answered ${response.status}`);
	return (await response.json()) as T;
}

export async function listLiveDuties(signal: AbortSignal): Promise<OjDuty[]> {
	const response = await fetch(`${API_BASE}${DUTIES_PATH}?live=true`, { signal });
	return (await answer<{ duties: OjDuty[] }>(response, 'GET duties')).duties;
}

export async function cancelDuty(id: string): Promise<OjDuty> {
	const response = await fetch(`${API_BASE}${DUTIES_PATH}/${encodeURIComponent(id)}/cancel`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ reason: 'you pressed Stop watching' })
	});
	return answer<OjDuty>(response, 'cancel duty');
}
