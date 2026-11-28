/**
 * Stems separation, from the UI's side: the plan, the enqueue, and the
 * arithmetic behind the TopBar progress bar.
 *
 * Everything testable lives here rather than in a `.svelte` file. The unit
 * suite is `node --test` with no DOM, so a component cannot be mounted and
 * anything worth asserting has to be reachable by import. The two components
 * that use this module (`StemsProgress.svelte`, `StemsPrompt.svelte`) are
 * therefore thin: they render what these functions return.
 *
 * NO FABRICATED PROGRESS. `stemsProgress` reduces real engine job rows and
 * nothing else. The asymptotic row-wash in `job-progress.svelte.ts` is a
 * different thing for a different surface (per-track analysis with no server
 * feedback); an engine-fed bar that invented motion would be lying about
 * money being spent.
 */

import { api, unwrap } from '$lib/api/rb-http';
import { ApiError } from '$lib/api/errors';

import { type Job, isTerminal, jobsStore, readJobPayload } from './jobs-store.svelte';

/** The engine's 409 code when the request duplicates an active job; its
 * detail carries that job (apps/engine_core/jobs/api.py STEMS_JOB_ACTIVE). */
export const STEMS_JOB_ACTIVE = 'stems_job_active';

/** The active job carried by the engine's duplicate refusal, or null when the
 * error is anything else (which then stays an error). */
export function adoptableStemsJob(exc: unknown): Job | null {
	if (!(exc instanceof ApiError) || exc.status !== 409 || exc.code !== STEMS_JOB_ACTIVE) return null;
	const detail = (exc.body as { detail?: { job?: unknown } } | null)?.detail;
	const job = detail?.job;
	if (typeof job !== 'object' || job === null) return null;
	return readJobPayload(job as Record<string, unknown>);
}

/** The engine kind. Must match `apps/stems/job.py::JOB_KIND`. */
export const STEMS_JOB_KIND = 'stems.separate';

/** Modal rungs, in ladder order. Mirrors `apps/stems/tiers.py::TIER_ORDER`
 * filtered to `where == 'modal'`; the plan endpoint refuses anything else. */
export const STEMS_TIERS = ['S', 'M', 'L'] as const;
export type StemsTier = (typeof STEMS_TIERS)[number];
export const DEFAULT_STEMS_TIER: StemsTier = 'M';

/** What separating the library would take. Mirrors `StemsPlanOut`. */
export interface StemsPlan {
	tier: string;
	tier_name: string;
	executor?: string;
	/** What every count below counts: songs over the present denominator (STEM-58), the enrich card's own unit. */
	unit: string;
	/** songs with audio on this Mac: pending + ready + unavailable */
	total: number;
	/** songs with no stems yet; exactly the set a scope job separates */
	pending: number;
	ready: number;
	/** songs that cannot be separated now (no source, or failed too often) */
	unavailable: number;
	/** library rows with no audio on this Mac, outside the denominator */
	unreachable_rows: number;
	estimate_seconds: number;
	estimate_usd: number;
	/** How this build reaches a GPU, or 'local' for on-device separation. */
	transport: string;
	transport_refusal: string | null;
	/** PERFMODE / feature-flag refusal for local executor; null when allowed. */
	local_refusal?: string | null;
}

/** Aggregate state of every stems job the store knows about. */
export interface StemsProgress {
	/** Is any stems job still running or queued? Drives whether the bar shows. */
	active: boolean;
	/** 0..1 across all active jobs, weighted equally per job. */
	progress: number;
	running: number;
	queued: number;
	failed: number;
	succeeded: number;
	/** The newest active job's message, or null. */
	message: string | null;
}

const ACTIVE_STATUSES = new Set(['queued', 'running', 'cancelling']);

/** Every stems job in the store, newest first (the store's own order). */
export function stemsJobs(jobs: readonly Job[]): Job[] {
	return jobs.filter((job) => job.kind === STEMS_JOB_KIND);
}

/** True when this stems job runs on-device (CloudSync local-only path). */
export function isLocalStemsJob(job: Job): boolean {
	const payload = job.payload as { tier?: string; executor?: string } | undefined;
	if (payload?.executor === 'local') return true;
	if (payload?.tier === 'LOCAL') return true;
	const argv = job.worker_argv;
	if (Array.isArray(argv) && argv.some((part) => String(part).includes('stems_local_worker'))) {
		return true;
	}
	return /local stems/i.test(job.message ?? '');
}

/**
 * Reduce stems job rows to one bar.
 *
 * Averaged per JOB, not per track. The job row carries a single 0..1 and no
 * per-track denominator, so weighting by track count would need a number the
 * row does not have -- and inventing one is how a bar ends up disagreeing
 * with the drawer beside it. Two jobs at 50% read as 50%.
 *
 * A queued job counts as 0 rather than being skipped: work that has not
 * started is still work outstanding, and skipping it makes the bar jump
 * backwards the moment it starts.
 */
export function stemsProgress(jobs: readonly Job[]): StemsProgress {
	const mine = stemsJobs(jobs);
	const active = mine.filter((job) => ACTIVE_STATUSES.has(job.status));
	const total = active.reduce((sum, job) => sum + clamp01(job.progress), 0);
	return {
		active: active.length > 0,
		progress: active.length === 0 ? 0 : total / active.length,
		running: mine.filter((job) => job.status === 'running').length,
		queued: mine.filter((job) => job.status === 'queued').length,
		failed: mine.filter((job) => job.status === 'failed').length,
		succeeded: mine.filter((job) => job.status === 'succeeded').length,
		message: active.find((job) => job.message)?.message ?? null
	};
}

function clamp01(value: number): number {
	if (!Number.isFinite(value)) return 0;
	return Math.max(0, Math.min(1, value));
}

/**
 * Minutes left on the active local stems job, from its own row: the time
 * since `started_at` scaled by the work still to do. Null when the row cannot
 * say (no start time, or no progress yet), so the title never invents one.
 */
export function localStemsMinutesLeft(jobs: readonly Job[], nowMs: number): number | null {
	const local = stemsJobs(jobs).find(
		(job) => isLocalStemsJob(job) && ACTIVE_STATUSES.has(job.status)
	);
	if (local === undefined || !local.started_at) return null;
	const startMs = Date.parse(local.started_at);
	const progress = clamp01(local.progress);
	if (!Number.isFinite(startMs) || progress <= 0 || progress >= 1) return null;
	const elapsedMs = Math.max(0, nowMs - startMs);
	return Math.max(1, Math.round((elapsedMs * (1 - progress)) / progress / 60_000));
}

/**
 * The bar's hover title. House rule: a numeric readout always says what the
 * number is, so this names the jobs behind the percentage rather than
 * leaving a bare bar on screen with no way to ask what it means.
 */
export function stemsProgressTitle(
	state: StemsProgress,
	jobs: readonly Job[] = [],
	nowMs: number = Date.now()
): string {
	if (!state.active) {
		if (state.failed > 0) {
			return `Stems separation: no job running. ${state.failed} failed, ${state.succeeded} succeeded. Open JOBS for the error.`;
		}
		return 'Stems separation: no job running.';
	}
	const local = stemsJobs(jobs).some(
		(job) => isLocalStemsJob(job) && ACTIVE_STATUSES.has(job.status)
	);
	const minutesLeft = local ? localStemsMinutesLeft(jobs, nowMs) : null;
	const parts = [
		local
			? `Generating stems locally ${Math.round(state.progress * 100)}%` +
				(minutesLeft === null ? '' : `, about ${minutesLeft} min left`)
			: `Stems separation ${Math.round(state.progress * 100)}% across ${state.running + state.queued} job(s)`,
		`${state.running} running, ${state.queued} queued`
	];
	if (state.failed > 0) parts.push(`${state.failed} failed`);
	if (state.message) parts.push(state.message);
	if (local) {
		return `${parts.join('. ')}. On-device separation; see JOBS to cancel.`;
	}
	return `${parts.join('. ')}. Separation runs on Modal GPUs and costs real money; see JOBS for per-job detail.`;
}

/** On-device separation. GPU minutes and dollars from the plan do not apply. */
export function isLocalStemsPlan(plan: StemsPlan): boolean {
	return plan.executor === 'local' || plan.transport === 'local' || plan.tier === 'LOCAL';
}

/** Human summary of a plan, for the install prompt. Every number named. */
export function stemsPlanSummary(plan: StemsPlan): string {
	const counts = `${plan.pending} of ${plan.total} songs still need stems (${plan.ready} already done, ${plan.unavailable} cannot be separated now; ${plan.unreachable_rows} library rows have no audio on this Mac)`;
	if (isLocalStemsPlan(plan)) return `${counts}. Runs on this machine.`;
	const minutes = Math.max(1, Math.round(plan.estimate_seconds / 60));
	const cost = plan.estimate_usd < 0.01 ? 'under $0.01' : `about $${plan.estimate_usd.toFixed(2)}`;
	return `${counts}. Roughly ${minutes} min on ${plan.tier_name} GPUs, ${cost}.`;
}

// ----- HTTP ---------------------------------------------------------------

/** What a stems run would take, before committing to it. */
export async function fetchStemsPlan(tier: StemsTier = DEFAULT_STEMS_TIER): Promise<StemsPlan> {
	return (await unwrap(
		api.GET('/api/v1/stems/plan', { params: { query: { tier } } })
	)) as StemsPlan;
}

/**
 * Enqueue separation for every track that still needs it.
 *
 * Sends a SCOPE, not a list of ids. The set is resolved in the worker at run
 * time, so a scan that finishes between this call and the spawn is included
 * rather than silently missed -- which is the normal case during install,
 * where the first scan and this prompt overlap.
 */
export async function enqueueStemsForPending(
	tier: StemsTier = DEFAULT_STEMS_TIER
): Promise<Job> {
	let job: Job;
	try {
		job = (await unwrap(
			api.POST('/api/v1/jobs', {
				body: { kind: STEMS_JOB_KIND, payload: { scope: 'pending', tier } }
			})
		)) as Job;
	} catch (exc) {
		// A scope job already queued does this work: the engine refuses the
		// duplicate atomically and hands that job back, which the prompt adopts
		// as its own enqueue rather than reporting a failure (Sol on #6819).
		const adopted = adoptableStemsJob(exc);
		if (adopted === null) throw exc;
		job = adopted;
	}
	jobsStore.upsert(job);
	return job;
}

/** Enqueue separation for named tracks. The right-click / per-track path. */
export async function enqueueStemsForTracks(
	stableIds: readonly string[],
	tier: StemsTier = DEFAULT_STEMS_TIER
): Promise<Job> {
	if (stableIds.length === 0) {
		throw new Error('enqueueStemsForTracks needs at least one stable id');
	}
	const job = (await unwrap(
		api.POST('/api/v1/jobs', {
			body: { kind: STEMS_JOB_KIND, payload: { stable_ids: [...stableIds], tier } }
		})
	)) as Job;
	jobsStore.upsert(job);
	return job;
}

export { isTerminal };
