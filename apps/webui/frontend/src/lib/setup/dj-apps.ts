/**
 * Screen-free DJ-app setup models for #15603.
 *
 * Detection counts are observations from reading each detected source, not a
 * promise about new tracks or playlists in Open DJ. Import enqueueing returns
 * the daemon's job or its refusal without rewriting either into UI shorthand.
 */

import type { components } from '../api-types';
import { ApiError, api, unwrap } from '../api/client';
import { shortenPath } from './present';
import { setupRefusal } from './setup-api';

export type DjApp = components['schemas']['DjAppOut'];
export type DjAppsDetection = components['schemas']['DjAppsDetectionOut'];
export type DjAppVendor = DjApp['vendor'];
export type SetupJob = components['schemas']['JobOut'];

export type DjAppImportResult =
	{ ok: true; job: SetupJob } | { ok: false; status: number | null; code: string; message: string };

const DISPLAY_NAMES: Record<DjAppVendor, string> = {
	serato: 'Serato DJ',
	traktor: 'Traktor',
	'rekordbox-xml': 'rekordbox XML',
	djay: 'djay',
	virtualdj: 'VirtualDJ',
	mixxx: 'Mixxx'
};

export interface DjAppCard {
	vendor: DjAppVendor;
	displayName: string;
	path: string;
	displayPath: string;
	tracks: number;
	playlists: number;
	countText: string;
	countTitle: string;
}

export interface DjAppFoldRow {
	vendor: DjAppVendor;
	displayName: string;
	path: string | null;
	displayPath: string | null;
	readable: false;
	reason: 'absent' | 'not_readable';
	statusText: 'Not found' | 'Not readable';
}

export interface DjAppCards {
	cards: DjAppCard[];
	fold: DjAppFoldRow[];
	foldLabel: 'Other apps';
}

export interface DjImportSummaryReport extends Record<string, unknown> {
	entries_seen?: number | null;
	playlists_written?: number | null;
	fields_kept?: Readonly<Record<string, number>> | null;
	fields_written?: Readonly<Record<string, number>> | null;
	entries_dropped_by_reader?: number | null;
	tracks_skipped?: number | null;
	tracks_skipped_deleted?: number | null;
	dry_run?: boolean | null;
}

/** Detect the six DJ-app sources through the generated daemon client. */
export async function detectDjApps(signal?: AbortSignal): Promise<DjAppsDetection> {
	const refusal = setupRefusal();
	if (refusal !== null) throw new Error(refusal);
	return unwrap(api.GET('/api/v1/setup/detect/dj-apps', { signal: signal ?? null }));
}

/** Queue one explicit source through the daemon's generated setup contract. */
export async function startDjAppImport(
	vendor: DjAppVendor,
	source: string
): Promise<DjAppImportResult> {
	const refusal = setupRefusal();
	if (refusal !== null) {
		return { ok: false, status: null, code: 'setup_unavailable', message: refusal };
	}
	try {
		const job = await unwrap(
			api.POST('/api/v1/setup/import/dj-app', {
				body: { vendor, source }
			})
		);
		return { ok: true, job };
	} catch (error) {
		if (error instanceof ApiError) {
			return { ok: false, status: error.status, code: error.code, message: error.message };
		}
		throw error;
	}
}

function isObservedCount(value: number | null | undefined): value is number {
	return (
		typeof value === 'number' && Number.isInteger(value) && Number.isFinite(value) && value >= 0
	);
}

function noun(count: number, singular: string, plural: string): string {
	return `${count} ${count === 1 ? singular : plural}`;
}

function isReadable(row: DjApp): row is DjApp & {
	path: string;
	tracks: number;
	playlists: number;
} {
	return (
		row.status === 'present' &&
		row.path !== null &&
		!(row.error ?? '').trim() &&
		isObservedCount(row.tracks) &&
		isObservedCount(row.playlists)
	);
}

function foldRow(row: DjApp): DjAppFoldRow {
	const absent = row.status === 'absent';
	return {
		vendor: row.vendor,
		displayName: DISPLAY_NAMES[row.vendor],
		path: row.path,
		displayPath: row.path === null ? null : shortenPath(row.path),
		readable: false,
		reason: absent ? 'absent' : 'not_readable',
		statusText: absent ? 'Not found' : 'Not readable'
	};
}

/** Split readable sources into cards and all other rows into “Other apps”. */
export function djAppCards(rows: readonly DjApp[]): DjAppCards {
	const cards: DjAppCard[] = [];
	const fold: DjAppFoldRow[] = [];
	for (const row of rows) {
		if (!isReadable(row)) {
			fold.push(foldRow(row));
			continue;
		}
		const tracks = row.tracks;
		const playlists = row.playlists;
		cards.push({
			vendor: row.vendor,
			displayName: DISPLAY_NAMES[row.vendor],
			path: row.path,
			displayPath: shortenPath(row.path),
			tracks,
			playlists,
			countText: `${noun(tracks, 'track', 'tracks')}, ${noun(playlists, 'playlist', 'playlists')}`,
			countTitle:
				'Counts read from the detected source; they are not necessarily new additions to Open DJ.'
		});
	}
	return { cards, fold, foldLabel: 'Other apps' };
}

function countOrZero(value: number | null | undefined): number {
	return typeof value === 'number' && Number.isFinite(value) ? value : 0;
}

function sumFields(fields: Readonly<Record<string, number>> | null | undefined): number {
	if (fields === null || fields === undefined) return 0;
	return Object.values(fields).reduce(
		(total, value) => total + (typeof value === 'number' && Number.isFinite(value) ? value : 0),
		0
	);
}

/** Turn a vendor report into one sentence with explicit, honest denominators. */
export function djImportSummary(report: DjImportSummaryReport): string {
	const tracks = countOrZero(report.entries_seen);
	const playlists = countOrZero(report.playlists_written);
	const kept = sumFields(report.fields_kept);
	const written = sumFields(report.fields_written);
	const dropped =
		countOrZero(report.entries_dropped_by_reader) +
		countOrZero(report.tracks_skipped) +
		countOrZero(report.tracks_skipped_deleted);
	if (report.dry_run === true) {
		return (
			`Would read ${noun(tracks, 'track', 'tracks')} and save ${noun(playlists, 'playlist', 'playlists')}; ` +
			`keep ${noun(kept, 'existing value', 'existing values')}, write ${noun(written, 'value', 'values')}, ` +
			`and drop ${noun(dropped, 'entry', 'entries')}.`
		);
	}
	return (
		`Read ${noun(tracks, 'track', 'tracks')} and saved ${noun(playlists, 'playlist', 'playlists')}; ` +
		`kept ${noun(kept, 'existing value', 'existing values')}, wrote ${noun(written, 'value', 'values')}, ` +
		`and dropped ${noun(dropped, 'entry', 'entries')}.`
	);
}
