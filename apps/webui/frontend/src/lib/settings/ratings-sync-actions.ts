/**
 * Safe ratings sync actions for command search and the Settings overlay
 * (#12988): a status read and a dry run, both through the typed API client.
 * Neither ever sends a live write: the dry run posts live=false, and a live
 * apply stays behind the CLI and the rekordbox writeback gate
 * (private-path-redacted, "Conflict policy": dry-run first).
 *
 * Each action resolves to the sentence the user reads. A missing or malformed
 * ratings-diff.csv is reported as such, never as an empty dry run; a failed
 * request rejects with the client's own error.
 */
import { getAssistantStatus, type AssistantStatus } from '$lib/assistant/assistant-api';
import {
	dryRunRbDjayRatingsSync,
	getRbDjayRatingsSyncStatus,
	type RbDjayRatingsDryRun,
	type RbDjayRatingsSyncStatus
} from '$lib/api';
import type { SettingActionId } from './catalog-types';

const BUILD_HINT = 'build one with the metadata plan (POST /api/v1/rb-djay-sync/metadata/plan)';

function _updatedAt(mtime: number): string {
	return `${new Date(mtime * 1000).toISOString().slice(0, 16).replace('T', ' ')} UTC`;
}

function _gate(status: RbDjayRatingsSyncStatus): string {
	return `Rekordbox writeback gate is ${status.writeback_enabled ? 'on' : 'off'}.`;
}

function _diffAt(status: RbDjayRatingsSyncStatus): string {
	return `ratings diff artifact at ${status.ratings_diff.path}`;
}

/** Resolutions a ratings apply turns into a write; `conflict` and `no_change` rows write nothing. */
const WRITE_RESOLUTIONS = new Set(['accept_rb', 'accept_djay']);

function _rows(count: number): string {
	return `${count} ${count === 1 ? 'row' : 'rows'}`;
}

/** Rows per resolution, sorted, with `(unresolved)` for an empty resolution. */
function _countsList(counts: Record<string, number>): string {
	return Object.entries(counts)
		.sort(([a], [b]) => a.localeCompare(b))
		.map(([resolution, count]) => `${resolution === '' ? '(unresolved)' : resolution} ${count}`)
		.join(', ');
}

/** What the diff holds: rows per resolution and how many would write, or why it cannot be counted. */
function _diffCounts(status: RbDjayRatingsSyncStatus): string {
	const { by_resolution, error } = status.ratings_counts;
	if (error !== null) return `Its rows cannot be counted: ${error}.`;
	const counts = Object.entries(by_resolution);
	const total = counts.reduce((sum, [, count]) => sum + count, 0);
	if (total === 0) return 'It has no rows.';
	const writes = counts.reduce(
		(sum, [resolution, count]) => sum + (WRITE_RESOLUTIONS.has(resolution) ? count : 0),
		0
	);
	const verdict = writes === 0 ? 'none would write' : `${writes} would write`;
	return `It has ${_rows(total)} (${_countsList(by_resolution)}): ${verdict}.`;
}

/** The sentence for a ratings sync status read: where the diff is, how fresh and what it holds, or that there is none. */
export function ratingsSyncStatusMessage(status: RbDjayRatingsSyncStatus): string {
	const diff = status.ratings_diff;
	if (status.ratings_counts.error !== null) {
		return `Ratings diff artifact at ${diff.path} is malformed: ${status.ratings_counts.error}. Repair or rebuild the artifact first. ${_gate(status)}`;
	}
	if (diff.mtime === null) return `No ${_diffAt(status)} yet: ${BUILD_HINT}. ${_gate(status)}`;
	return `Ratings diff at ${diff.path}, updated ${_updatedAt(diff.mtime)}. ${_diffCounts(status)} ${_gate(status)}`;
}

/** The sentence for a ratings dry run: rows per resolution, or why nothing was dry run. */
export function ratingsSyncDryRunMessage(
	status: RbDjayRatingsSyncStatus,
	dryRun: RbDjayRatingsDryRun | null
): string {
	if (status.ratings_counts.error !== null) {
		return `Ratings sync dry run did not run: the ${_diffAt(status)} is malformed: ${status.ratings_counts.error}. Repair or rebuild the artifact first. Nothing was written.`;
	}
	if (status.ratings_diff.mtime === null || dryRun === null) {
		return `Ratings sync dry run did not run: there is no ${_diffAt(status)}; ${BUILD_HINT}. Nothing was written.`;
	}
	if (dryRun.row_count === 0) {
		return 'Ratings sync dry run: the ratings diff has no rows, so there is nothing to sync. Nothing was written.';
	}
	return `Ratings sync dry run: ${_rows(dryRun.row_count)} (${_countsList(dryRun.summary)}). Nothing was written.`;
}

/** The OJ row's answer: what OJ is and whether chat has a model (#16209). */
export function assistantStatusMessage(
	status: Pick<AssistantStatus, 'configured' | 'model'>
): string {
	const intro = "OJ is the app's assistant; open him with the OJ button in the top bar.";
	if (status.configured) return `${intro} A model is connected (${status.model}).`;
	return `${intro} No model is connected, so he runs instant commands only. To chat, add an OpenRouter key or the Open DJ gateway address and install token to the engine environment and restart it.`;
}

/** Runs one catalog action and resolves with the sentence to show; a request failure rejects. */
export async function runSettingAction(action: SettingActionId): Promise<string> {
	if (action === 'assistant_status') return assistantStatusMessage(await getAssistantStatus());
	const status = await getRbDjayRatingsSyncStatus();
	if (action === 'ratings_sync_status') return ratingsSyncStatusMessage(status);
	if (action === 'ratings_sync_dry_run') {
		// The service reads a missing or malformed diff as zero rows; ask first so neither reads as "nothing to sync".
		const dryRun =
			status.ratings_diff.mtime === null || status.ratings_counts.error !== null
				? null
				: await dryRunRbDjayRatingsSync();
		return ratingsSyncDryRunMessage(status, dryRun);
	}
	if (action === 'variant_picks_export') {
		const { runVariantPicksExportAction } = await import('./variant-picks-actions');
		return runVariantPicksExportAction();
	}
	const unhandled: never = action;
	throw new Error(`Unhandled setting action: ${String(unhandled)}`);
}
