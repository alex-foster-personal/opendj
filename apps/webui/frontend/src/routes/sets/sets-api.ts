/** Typed HTTP contract for the Session/REC surface. */

import type { components } from '$lib/api-types';
import { API_BASE, ApiError, api, unwrap } from '$lib/api/client';

export const SETS_API_BASE = API_BASE;
const SETS_PATH = '/api/sets';

export type RecorderStatus = components['schemas']['RecorderStatus'];

/** The source names the daemon accepts, taken from the generated schema so
 *  this list cannot drift from `SourceName` in apps/sets/api.py again: it was
 *  still missing 'opendj_decks' after PR #605 added it server-side. */
export type RecorderSourceName = NonNullable<
	components['schemas']['RecorderStartRequest']['sources']
>[number];

export type RecorderDevices = components['schemas']['RecorderDevicesResponse'];

/** The recording quality setting and every choice with its predicted size per hour. */
export type RecordingQuality = components['schemas']['RecordingQualityResponse'];

/** What REC records (SET-12), required on every start, never defaulted:
 *  `master` the app's own master mix, `loopback` / `external` one input by
 *  name (or raw ffmpeg index), `none` the tracklist only (SET-10). The daemon
 *  422s an input with master/none, or none with loopback/external. */
export type RecordSource = components['schemas']['RecorderStartRequest']['source'];

export interface RecorderStartInput {
	session_id: string | null;
	source: RecordSource;
	ffmpeg_device_idx?: number;
	device_name?: string;
	sources: RecorderSourceName[];
}

export interface SessionSummary {
	session_id: string;
	started_at: string;
	ended_at: string | null;
	duration_s: number | null;
	event_count: number;
	transition_count: number;
	share_state: 'private' | 'shared_local' | 'shared_cloud';
}

export interface AudioSegment {
	name: string;
	start_t_s: number;
	duration_s: number | null;
	size_bytes: number;
}

export interface Transition {
	idx: number;
	t_change_s: number;
	from_deck: string | null;
	to_deck: string | null;
	from_track: string | null;
	to_track: string | null;
	predicted_class: string;
	confidence: number;
}

export interface SessionDetail {
	summary: SessionSummary;
	manifest: {
		capture_device: string;
		deck_sources: string[];
		watermark: string;
		audio_peak_dbfs?: number | null;
		clipped_samples?: number | null;
		clip_events?: number | null;
	};
	segments: AudioSegment[];
}

export type MetadataShare = components['schemas']['MetadataShareResponse'];
/** One recorded transition a hosted replay can be cut around (SETREC-13). */
export type Pairing = components['schemas']['PairingRow'];
/** An unguessable static link that replays the mix with its controls moving. */
export type ReplayShare = components['schemas']['ReplayShareResponse'];

export interface TimelineEvent {
	session_id: string;
	timestamp_s: number;
	wall_clock: string;
	action: string;
	source: string;
	deck: string | null;
	track_stable_id: string | null;
	value: Record<string, unknown>;
}

/** Preserve the pre-client Error(detail) contract for non-2xx responses. */
export function rethrowSetsError(error: unknown): never {
	if (error instanceof ApiError) {
		const d = (error.body as { detail?: unknown } | null)?.detail;
		throw new Error(typeof d === 'string' ? d : `${error.status} ${error.response.statusText}`);
	}
	throw error;
}

export async function getRecorderStatus(): Promise<RecorderStatus> {
	try {
		return await unwrap(api.GET('/api/sets/recorder', {}));
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function startRecorder(input: RecorderStartInput): Promise<RecorderStatus> {
	try {
		return await unwrap(
			api.POST('/api/sets/recorder/start', {
				body: input
			})
		);
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function getRecordingQuality(): Promise<RecordingQuality> {
	try {
		return await unwrap(api.GET('/api/sets/recorder/quality'));
	} catch (error) {
		rethrowSetsError(error);
	}
}

/** Store the quality the NEXT recording uses; a running one keeps its format. */
export async function setRecordingQuality(quality: string): Promise<RecordingQuality> {
	try {
		return await unwrap(api.PUT('/api/sets/recorder/quality', { body: { quality } }));
	} catch (error) {
		rethrowSetsError(error);
	}
}

/** SETREC-15677: answer "Continue recording from where you were?". */
export async function answerRecorderContinue(answer: 'continue' | 'stop'): Promise<RecorderStatus> {
	try {
		return await unwrap(api.POST('/api/sets/recorder/continue', { body: { answer } }));
	} catch (error) {
		rethrowSetsError(error);
	}
}

/** SETREC-15677: whether the first deck play starts REC (SETREC-11802b). */
export async function getRecorderAutoStart(): Promise<boolean> {
	try {
		return (await unwrap(api.GET('/api/sets/recorder/auto-start', {}))).enabled;
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function getRecorderAutoSettings(): Promise<
	components['schemas']['RecorderAutoRequest']
> {
	try {
		return await unwrap(api.GET('/api/sets/recorder/auto', {}));
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function stopRecorder(sessionId: string): Promise<RecorderStatus> {
	try {
		return await unwrap(
			api.POST('/api/sets/recorder/{session_id}/stop', {
				params: { path: { session_id: sessionId } }
			})
		);
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function recoverRecorder(
	sessionId: string,
	expectedPid: number
): Promise<RecorderStatus> {
	try {
		return await unwrap(
			api.POST('/api/sets/recorder/{session_id}/recover', {
				params: { path: { session_id: sessionId } },
				body: { expected_pid: expectedPid }
			})
		);
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function listSessions(): Promise<SessionSummary[]> {
	try {
		return (await unwrap(api.GET('/api/sets', {}))) as SessionSummary[];
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function getSession(sessionId: string): Promise<SessionDetail> {
	try {
		return (await unwrap(
			api.GET('/api/sets/{session_id}', {
				params: { path: { session_id: sessionId } }
			})
		)) as SessionDetail;
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function getTimeline(sessionId: string): Promise<TimelineEvent[]> {
	try {
		const { data } = await api.GET('/api/sets/{session_id}/timeline', {
			params: { path: { session_id: sessionId } },
			parseAs: 'text'
		});
		return String(data ?? '')
			.split('\n')
			.filter((line) => line.trim() !== '')
			.map((line, index) => {
				try {
					return JSON.parse(line) as TimelineEvent;
				} catch (error) {
					throw new Error(`Malformed timeline event at line ${index + 1}: ${error}`);
				}
			});
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function getTransitions(sessionId: string): Promise<Transition[]> {
	try {
		return (await unwrap(
			api.GET('/api/sets/{session_id}/transitions', {
				params: { path: { session_id: sessionId } }
			})
		)) as Transition[];
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function getMetadataShare(sessionId: string): Promise<MetadataShare> {
	try {
		return await unwrap(
			api.GET('/api/sets/{session_id}/share', {
				params: { path: { session_id: sessionId } }
			})
		);
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function publishMetadataShare(sessionId: string): Promise<MetadataShare> {
	try {
		return await unwrap(
			api.POST('/api/sets/{session_id}/share', {
				params: { path: { session_id: sessionId } },
				body: { confirm_metadata_only: true }
			})
		);
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function listPairings(sessionId: string): Promise<Pairing[]> {
	try {
		return await unwrap(
			api.GET('/api/sets/{session_id}/pairings', {
				params: { path: { session_id: sessionId } }
			})
		);
	} catch (error) {
		rethrowSetsError(error);
	}
}

/** Publish a hosted replay of one pairing (`pairingIndex`) or the whole set (`null`). Plays the recorded audio. */
export async function publishReplayShare(
	sessionId: string,
	pairingIndex: number | null
): Promise<ReplayShare> {
	try {
		return await unwrap(
			api.POST('/api/sets/{session_id}/replay-share', {
				params: { path: { session_id: sessionId } },
				body: { confirm_contains_audio: true, pairing_index: pairingIndex }
			})
		);
	} catch (error) {
		rethrowSetsError(error);
	}
}

export function sessionAudioUrl(sessionId: string, segmentName: string): string {
	return `${SETS_API_BASE}${SETS_PATH}/${encodeURIComponent(sessionId)}/audio/${encodeURIComponent(segmentName)}`;
}

export interface SoundcloudTracklistRow {
	timestamp_s: number;
	timestamp_label: string;
	title: string | null;
	artist: string | null;
	track_stable_id: string | null;
	source: string | null;
	deck: string | null;
	display_name: string;
}

export interface SoundcloudExport {
	kind: 'metadata_only';
	session_id: string;
	audio_upload: 'not_offered';
	takeover: 'not_offered';
	rights_position: 'unsettled';
	licensing_reminder: string;
	tracklist: SoundcloudTracklistRow[];
	comment: string | null;
	acknowledged?: boolean;
}

export async function getSoundcloudExport(sessionId: string): Promise<SoundcloudExport> {
	try {
		return (await unwrap(
			api.GET('/api/sets/{session_id}/soundcloud-export', {
				params: { path: { session_id: sessionId } }
			})
		)) as SoundcloudExport;
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function acknowledgeSoundcloudExport(sessionId: string): Promise<SoundcloudExport> {
	try {
		return (await unwrap(
			api.POST('/api/sets/{session_id}/soundcloud-export', {
				params: { path: { session_id: sessionId } },
				body: { acknowledge_rights: true }
			})
		)) as SoundcloudExport;
	} catch (error) {
		rethrowSetsError(error);
	}
}

export type TracklistRow = components['schemas']['TracklistRowModel'];
export type Tracklist = components['schemas']['TracklistResponse'];
export type TracklistCopyFormat = 'txt' | 'md' | 'csv' | 'timestamped' | 'soundcloud';
export type TracklistFileFormat = 'cue' | 'm3u8';

export async function getTracklist(sessionId: string): Promise<Tracklist> {
	try {
		return await unwrap(
			api.GET('/api/sets/{session_id}/tracklist', {
				params: { path: { session_id: sessionId } }
			})
		);
	} catch (error) {
		rethrowSetsError(error);
	}
}

export async function getTracklistText(
	sessionId: string,
	format: TracklistCopyFormat
): Promise<string> {
	try {
		const query = format === 'soundcloud' ? ({ acknowledge_rights: true } as const) : ({} as const);
		const { data } = await api.GET('/api/sets/{session_id}/tracklist.{fmt}', {
			params: {
				path: { session_id: sessionId, fmt: format },
				query
			},
			parseAs: 'text'
		});
		return String(data ?? '');
	} catch (error) {
		rethrowSetsError(error);
	}
}

export function tracklistExportUrl(sessionId: string, format: TracklistFileFormat): string {
	return `${SETS_API_BASE}${SETS_PATH}/${encodeURIComponent(sessionId)}/tracklist.${format}`;
}
