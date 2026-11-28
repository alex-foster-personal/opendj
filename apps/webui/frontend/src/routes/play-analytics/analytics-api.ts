/** Fail-fast route-local client for the read-only play-analytics contract. */
import { API_BASE, api, unwrap } from '$lib/api/client';
import { ApiError, readApiErrorStatus } from '$lib/api/errors';
import {
	SHARE_STATES,
	type AnalyticsFilters,
	type AnalyticsSession,
	type AnalyticsSummary,
	type AnalyticsTrack,
	type PlayAnalyticsResponse,
	type ShareState
} from './types';

function asObject(value: unknown, context: string): Record<string, unknown> {
	if (typeof value !== 'object' || value === null || Array.isArray(value)) {
		throw new Error(`play-analytics: ${context} is not an object`);
	}
	return value as Record<string, unknown>;
}

function asString(value: unknown, context: string): string {
	if (typeof value !== 'string') throw new Error(`play-analytics: ${context} is not a string`);
	return value;
}

function asNullableString(value: unknown, context: string): string | null {
	if (value === null) return null;
	return asString(value, context);
}

function asNumber(value: unknown, context: string): number {
	if (typeof value !== 'number' || !Number.isFinite(value)) {
		throw new Error(`play-analytics: ${context} is not a finite number`);
	}
	return value;
}

function asOptionalNumber(value: unknown, context: string): number | null {
	return value === undefined || value === null ? null : asNumber(value, context);
}

function _durationWords(seconds: number): string {
	if (seconds % 60 === 0) {
		const minutes = seconds / 60;
		return minutes === 1 ? '1 minute' : `${minutes} minutes`;
	}
	return seconds === 1 ? '1 second' : `${seconds} seconds`;
}

/**
 * WEBUI-16156b: why the plays count is lower than the loads a DJ remembers.
 * Loads shorter than the engine's min audible time are not plays; say so.
 */
export function shortLoadsNote(
	summary: Pick<AnalyticsSummary, 'plays_below_min_audible'>,
	filters: Pick<AnalyticsFilters, 'min_audible_s'>
): string | null {
	const dropped = summary.plays_below_min_audible;
	if (dropped === null || dropped === 0 || filters.min_audible_s === null) return null;
	const span = _durationWords(filters.min_audible_s);
	return dropped === 1
		? `1 track load played for less than ${span}, so it is not counted as a play.`
		: `${dropped} track loads played for less than ${span}, so they are not counted as plays.`;
}

function asArray(value: unknown, context: string): unknown[] {
	if (!Array.isArray(value)) throw new Error(`play-analytics: ${context} is not an array`);
	return value;
}

function asShareState(value: unknown, context: string): ShareState {
	const state = asString(value, context);
	if (!(SHARE_STATES as readonly string[]).includes(state)) {
		throw new Error(`play-analytics: ${context} has unknown value '${state}'`);
	}
	return state as ShareState;
}

function parseSession(value: unknown, index: number): AnalyticsSession {
	const context = `sessions[${index}]`;
	const row = asObject(value, context);
	return {
		session_id: asString(row.session_id, `${context}.session_id`),
		started_at: asString(row.started_at, `${context}.started_at`),
		ended_at: asNullableString(row.ended_at, `${context}.ended_at`),
		duration_s: row.duration_s === null ? null : asNumber(row.duration_s, `${context}.duration_s`),
		share_state: asShareState(row.share_state, `${context}.share_state`),
		play_count: asNumber(row.play_count, `${context}.play_count`),
		unique_track_count: asNumber(row.unique_track_count, `${context}.unique_track_count`)
	};
}

function parseTrack(value: unknown, index: number): AnalyticsTrack {
	const context = `top_tracks[${index}]`;
	const row = asObject(value, context);
	return {
		stable_id: asString(row.stable_id, `${context}.stable_id`),
		title: asNullableString(row.title, `${context}.title`),
		artist: asNullableString(row.artist, `${context}.artist`),
		play_count: asNumber(row.play_count, `${context}.play_count`),
		last_played_at: asString(row.last_played_at, `${context}.last_played_at`)
	};
}

export function validatePlayAnalyticsResponse(raw: unknown): PlayAnalyticsResponse {
	const response = asObject(raw, 'response');
	if (response.schema_version !== 1) {
		throw new Error(`play-analytics: unsupported schema_version '${String(response.schema_version)}'`);
	}
	const filters = asObject(response.filters, 'filters');
	const shareState = filters.share_state === null ? null : asShareState(filters.share_state, 'filters.share_state');
	const summary = asObject(response.summary, 'summary');
	return {
		schema_version: 1,
		filters: {
			share_state: shareState,
			limit: asNumber(filters.limit, 'filters.limit'),
			min_audible_s: asOptionalNumber(filters.min_audible_s, 'filters.min_audible_s')
		},
		summary: {
			sessions: asNumber(summary.sessions, 'summary.sessions'),
			plays: asNumber(summary.plays, 'summary.plays'),
			unique_tracks: asNumber(summary.unique_tracks, 'summary.unique_tracks'),
			completed_duration_s: asNumber(
				summary.completed_duration_s,
				'summary.completed_duration_s'
			),
			plays_below_min_audible: asOptionalNumber(
				summary.plays_below_min_audible,
				'summary.plays_below_min_audible'
			)
		},
		sessions: asArray(response.sessions, 'sessions').map(parseSession),
		top_tracks: asArray(response.top_tracks, 'top_tracks').map(parseTrack)
	};
}

/**
 * No sets have been recorded on this machine yet, so the event store file was
 * never created. That is the normal state of a new library, not a fault: the
 * page shows an empty state instead of the server's 503 detail and path.
 * Every other 503 (a missing table, a corrupt row) still fails loudly.
 */
export class NoEventStoreError extends Error {
	constructor() {
		super('play-analytics: no sets recorded yet (event store not created)');
		this.name = 'NoEventStoreError';
	}
}

/** The server's AnalyticsSchemaError text for a store file that does not exist. */
/** The prefix `apps/play_analytics/query.py` puts on a missing store's 503
 *  detail; `tests/play_analytics/test_surfaces.py` holds the server to it. */
export const NO_EVENT_STORE_DETAIL = 'event store does not exist:';

function _noEventStoreDetail(detail: unknown): string | null {
	if (typeof detail === 'string') return detail;
	if (typeof detail === 'object' && detail !== null && !Array.isArray(detail)) {
		const message = (detail as { message?: unknown }).message;
		if (typeof message === 'string') return message;
	}
	return null;
}

function apiErrorBodyText(error: unknown): string {
	if (error instanceof ApiError) return error.bodyText;
	if (typeof error === 'object' && error !== null && 'bodyText' in error) {
		const bodyText = (error as ApiError).bodyText;
		if (typeof bodyText === 'string') return bodyText;
	}
	return '';
}

export function isNoEventStore(status: number, bodyText: string, message = ''): boolean {
	if (status !== 503) return false;
	if (message.startsWith(NO_EVENT_STORE_DETAIL)) return true;
	try {
		const detail = _noEventStoreDetail((JSON.parse(bodyText) as { detail?: unknown }).detail);
		return detail !== null && detail.startsWith(NO_EVENT_STORE_DETAIL);
	} catch {
		return false;
	}
}

export function isNoEventStoreError(error: unknown): error is NoEventStoreError {
	return (
		error instanceof NoEventStoreError ||
		(typeof error === 'object' && error !== null && (error as Error).name === 'NoEventStoreError')
	);
}

export async function fetchPlayAnalytics(
	shareState: ShareState | null,
	limit: number
): Promise<PlayAnalyticsResponse> {
	const query = new URLSearchParams();
	if (shareState !== null) query.set('share_state', shareState);
	query.set('limit', String(limit));
	const endpoint = `${API_BASE}/api/play-analytics?${query.toString()}`;
	let data: unknown;
	try {
		data = await unwrap(
			api.GET('/api/play-analytics', {
				params: { query: { share_state: shareState, limit } }
			})
		);
	} catch (error) {
		const status = readApiErrorStatus(error);
		if (status !== null) {
			const bodyText = apiErrorBodyText(error);
			const message = error instanceof Error ? error.message : String(error);
			if (
				isNoEventStore(status, bodyText, message) ||
				message.includes(NO_EVENT_STORE_DETAIL)
			) {
				throw new NoEventStoreError();
			}
			throw new Error(`GET /api/play-analytics failed: ${status} ${bodyText.slice(0, 300)}`);
		}
		throw new Error(
			`daemon unreachable at ${endpoint} (${error instanceof Error ? error.message : String(error)})`
		);
	}
	return validatePlayAnalyticsResponse(data);
}
