/**
 * The onboarding starter pack button (ONBOARD-17120).
 *
 * One click: POST /api/v1/setup/starter-pack/install queues the job that
 * downloads, verifies, imports and playlists the pack; this module then watches
 * GET /api/v1/jobs/{id}. Agents drive the same two endpoints (or
 * `opendj starter-pack install`, MCP `starter_pack_install`).
 *
 * Requirements (mini-PRD):
 *   ✔︎ every call goes through `api` + `unwrap` (typed from openapi.json).
 *     [if] a raw fetch( appears in this file [then ⛔️] broken
 *   ✔︎ offline is a state the card renders, never a thrown page error.
 *     [if] an offline status leaves the button enabled with no explanation [then ⛔️] broken
 */

import type { components } from '../api-types';
import { api, unwrap } from '../api/client';

export type StarterPackStatus = components['schemas']['StarterPackStatusOut'];
type Job = components['schemas']['JobOut'];

const TERMINAL = new Set(['succeeded', 'failed', 'cancelled']);
const POLL_MS = 800;

class StarterPack {
	status = $state<StarterPackStatus | null>(null);
	loadError = $state<string | null>(null);
	job = $state<Job | null>(null);
	busy = $derived(this.job !== null && !TERMINAL.has(this.job.status));

	async refresh(): Promise<void> {
		try {
			this.status = await unwrap(api.GET('/api/v1/setup/starter-pack'));
			this.loadError = null;
		} catch (error) {
			this.loadError = error instanceof Error ? error.message : String(error);
		}
	}

	async install(): Promise<void> {
		if (this.busy) return;
		this.job = await unwrap(api.POST('/api/v1/setup/starter-pack/install'));
		while (this.job !== null && !TERMINAL.has(this.job.status)) {
			await new Promise((resolve) => setTimeout(resolve, POLL_MS));
			const id: string = this.job.id;
			this.job = await unwrap(
				api.GET('/api/v1/jobs/{job_id}', { params: { path: { job_id: id } } })
			);
		}
		await this.refresh();
	}
}

export const starterPack = new StarterPack();
