export const SHARE_STATES = ['private', 'shared_local', 'shared_cloud'] as const;
export type ShareState = (typeof SHARE_STATES)[number];

export interface AnalyticsFilters {
	share_state: ShareState | null;
	limit: number;
	/** Loads shorter than this many seconds are not counted as plays; null from an older engine. */
	min_audible_s: number | null;
}

export interface AnalyticsSummary {
	sessions: number;
	plays: number;
	unique_tracks: number;
	completed_duration_s: number;
	/** Loads dropped by the min_audible_s rule; null from an older engine. */
	plays_below_min_audible: number | null;
}

export interface AnalyticsSession {
	session_id: string;
	started_at: string;
	ended_at: string | null;
	duration_s: number | null;
	share_state: ShareState;
	play_count: number;
	unique_track_count: number;
}

export interface AnalyticsTrack {
	stable_id: string;
	title: string | null;
	artist: string | null;
	play_count: number;
	last_played_at: string;
}

export interface PlayAnalyticsResponse {
	schema_version: 1;
	filters: AnalyticsFilters;
	summary: AnalyticsSummary;
	sessions: AnalyticsSession[];
	top_tracks: AnalyticsTrack[];
}
