/**
 * Typed fetch helpers for the 4 NEW rb-assets endpoints
 * (COMPONENT-MAP.md section 2), plus re-exports of the existing
 * track/playlist client so /performance builders import everything
 * API-shaped from this one module.
 *
 * Base URL: mirrors src/lib/api.ts (relative '/api/...' in the browser via
 * the Vite dev proxy / prod same-origin; absolute host during SSR), with a
 * VITE_API_BASE env override shared with the hand-written API client.
 *
 * Fail-fast: every helper checks r.ok and throws RbApiError carrying the
 * backend's explicit {"detail": {code, message}} payload. No silent
 * fallbacks, no invented data.
 */

import { relatedCriteriaQuery, type RelatedCriteriaPrefs } from './related-criteria-prefs';
import {
	API_BASE,
	ApiError,
	getTrack,
	patchTrack,
	searchCollection as searchCollectionApi,
	timeoutSignal,
	type SearchCollectionParams,
	type SearchHit,
	type SearchResults
} from '$lib/api';
import { normalizeRating } from '$lib/rating';
import type { BpmAlternative, BpmAlternativeSource } from '$lib/rb/bpm-dispute';
import type { PlaylistDetail, PlaylistSummary, Track } from '$lib/api';
import type { components } from '$lib/api-types';
import type { TrackSourceWire } from './source-cell';
import { api, unwrap } from '$lib/api/rb-http';
import { releaseBody } from '$lib/api/release-body';
import { RbApiError } from './api-rb-error';
import { anlzTrackRevision, currentAnlzFetchGeneration } from './anlz-fetch-generation';
import { optionalResources } from './optional-resource-availability';
import type { AnlzCue, AnlzData, HotCueMutation, HotCueSlotState } from './anlz-types';
import { parseVocals, vocalsOf } from './vocals';
import type { AnlzWithVocals, Vocals } from './vocals';
import type { HotCueSlot } from './hot-cue-types';
export type { HotCueReversal, HotCueMutation, HotCueSlotState } from './anlz-types';
import type { QualityRung, RbMeta, TrackQuality } from './library-types';
import type { GridQualityRow } from './analysis-issues';
import type { LyricsRowSummary } from './lyrics/types';
import { anlzQuery, defaultAnlzPoints } from './runtime-policy-points';
import { artworkUrl } from './artwork-url';
import type { TempoCurveData } from '$lib/components/rb/wave/tempo-marks';
import {
	isUsbTrackId,
	loadStickSessionEdits,
	refuseStickRead,
	refuseStickWrite,
	trackApiPath
} from './track-source';
import { beginStemWork } from './stem-decode-policy';
import {
	anlzPersistKey,
	anlzPersistStore,
	persistAnlz,
	readPersistedAnlz,
	touchPersistedAnlz
} from '$lib/components/rb/wave/anlz-idb-cache';
import type { StemFetchProgress } from './stem-types';

// Re-export the existing hand-written client (RECON-FRONTEND 3).
export {
	ConflictError,
	getHealth,
	getPlaylist,
	getTrack,
	listPlaylists,
	listTracks,
	patchTrack,
	pingHealth,
	timeoutSignal
} from '$lib/api';
export type { HealthOut, PlaylistDetail, PlaylistSummary, Track, TracksPage } from '$lib/api';

export const RB_API_BASE: string = API_BASE;

export { RbApiError } from './api-rb-error';

import type { FileAvailabilityStatus } from './file-availability';
export type { FileAvailabilityStatus } from './file-availability';

export type TrackLyrics = {
	stable_id: string;
	source: string;
	lines: Array<{ start_ms: number; text: string }>;
};

// ----------------------------------------------------------- _helpers

/** Reads (and so releases) the error body before throwing: every non-OK
 * branch that calls this leaves no Response body open (PERF-LEAK-01). Never
 * cancel `r` before calling it, or the error message is lost. */
async function _throwRbApiError(r: Response): Promise<never> {
	// Backend contract: errors are explicit JSON {"detail": {code, message}}
	// (COMPONENT-MAP 2 shared plumbing). ServerErrorMiddleware emits plain
	// text for unhandled errors, so parse text defensively to preserve the
	// HTTP status rather than leaking a JSON SyntaxError to the user.
	const text = await r.text();
	let body: unknown;
	try {
		body = JSON.parse(text) as unknown;
	} catch {
		throw new RbApiError(r.status, `HTTP_${r.status}`, text.slice(0, 200));
	}

	const detail =
		typeof body === 'object' && body !== null && 'detail' in body ? body.detail : undefined;
	if (
		typeof detail === 'object' &&
		detail !== null &&
		'code' in detail &&
		'message' in detail &&
		typeof detail.code === 'string' &&
		typeof detail.message === 'string'
	) {
		throw new RbApiError(r.status, detail.code, detail.message);
	}

	throw new RbApiError(r.status, `HTTP_${r.status}`, text.slice(0, 200));
}

async function _fetchJson<T>(path: string, cache?: RequestCache): Promise<T> {
	const init: RequestInit = { headers: { Accept: 'application/json' } };
	if (cache !== undefined) init.cache = cache;
	const r = await fetch(`${RB_API_BASE}${path}`, init);
	if (!r.ok) await _throwRbApiError(r);
	return (await r.json()) as T;
}

/** LIBUX-10046: one Related Tracks row, the playlist row plus its score. */
export interface RelatedHitWire extends PlaylistTrackRowWire {
	score: number;
	matched: string[];
}

export interface RelatedResultsWire {
	seed_stable_id: string;
	criteria: RelatedCriteriaPrefs;
	items: RelatedHitWire[];
	total: number;
}

/** LIBUX-10046: tracks related to `stableId` under `criteria` (all seven sent). */
export async function fetchRelatedTracks(
	stableId: string,
	criteria: RelatedCriteriaPrefs,
	limit = 50
): Promise<RelatedResultsWire> {
	// Spec 4b: Related scores the library collection; no stick route exists.
	refuseStickRead(stableId, 'related tracks');
	const query = relatedCriteriaQuery(criteria);
	query.set('limit', String(limit));
	return _fetchJson<RelatedResultsWire>(
		trackApiPath(stableId, `/related?${query.toString()}`),
		'no-store'
	);
}

/** GRID-OCTAVE-02: store which tempo a disputed track is served at (the hover card's one click).
 * Throws `RbApiError` on refusal so the caller shows it. */
export async function putBpmPick(
	stableId: string,
	source: BpmAlternativeSource
): Promise<{ stable_id: string; source: BpmAlternativeSource | null }> {
	refuseStickWrite(stableId, 'pick the BPM');
	const r = await fetch(`${RB_API_BASE}/api/v1/tracks/${encodeURIComponent(stableId)}/bpm-pick`, {
		method: 'PUT',
		headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
		body: JSON.stringify({ source })
	});
	if (!r.ok) await _throwRbApiError(r);
	return (await r.json()) as { stable_id: string; source: BpmAlternativeSource | null };
}

/** ANALYSIS-11723: one track's own BPM range for the beatgrid analysis. */
export type AnalysisRangeOut = {
	stable_id: string;
	range: string | null;
	effective: string;
	choices: string[];
};

async function _writeAnalysisRange(stableId: string, init: RequestInit): Promise<AnalysisRangeOut> {
	refuseStickWrite(stableId, 'set the BPM range');
	const r = await fetch(
		`${RB_API_BASE}/api/v1/tracks/${encodeURIComponent(stableId)}/analysis-range`,
		{ ...init, headers: { Accept: 'application/json', 'Content-Type': 'application/json' } }
	);
	if (!r.ok) await _throwRbApiError(r);
	return (await r.json()) as AnalysisRangeOut;
}

/** Store the track's own BPM range (one of the presets; 422 ANALYSIS_RANGE_INVALID otherwise). */
export function putAnalysisRange(stableId: string, range: string): Promise<AnalysisRangeOut> {
	return _writeAnalysisRange(stableId, { method: 'PUT', body: JSON.stringify({ range }) });
}

/** Back to the global BPM band for this track. */
export function clearAnalysisRange(stableId: string): Promise<AnalysisRangeOut> {
	return _writeAnalysisRange(stableId, { method: 'DELETE' });
}

export async function fetchTrackifyLibraryRevision(): Promise<string> {
	const payload = await _fetchJson<{ revision: unknown }>('/api/v1/tracks/revision', 'no-store');
	if (typeof payload.revision !== 'string' || payload.revision === '') {
		throw new Error('Trackify: library revision response is invalid');
	}
	return payload.revision;
}

/** The shared GET-JSON path (RbApiError on non-2xx), for route-lazy modules
 * that keep their endpoint helpers out of this first-paint module. */
export { _fetchJson as fetchRbJson };

function _parseTrackLyrics(raw: unknown, stableId: string): TrackLyrics {
	if (typeof raw !== 'object' || raw === null) throw new Error('lyrics response must be an object');
	const lyrics = raw as { stable_id?: unknown; source?: unknown; lines?: unknown };
	if (lyrics.stable_id !== stableId || typeof lyrics.source !== 'string' || !lyrics.source) {
		throw new Error('lyrics response has invalid stable_id or source');
	}
	if (!Array.isArray(lyrics.lines) || lyrics.lines.length === 0) {
		throw new Error('lyrics response has no line-level lyrics');
	}
	let previousStartMs = -1;
	const lines = lyrics.lines.map((line, index) => {
		if (typeof line !== 'object' || line === null)
			throw new Error(`lyrics line ${index} is invalid`);
		const value = line as { start_ms?: unknown; text?: unknown };
		if (
			typeof value.start_ms !== 'number' ||
			!Number.isInteger(value.start_ms) ||
			value.start_ms < 0 ||
			// Equal stamps are valid LRC (two lines sung at once), and the
			// server's cache reader accepts them (apps/lyrics/cache.py); only a
			// line that starts BEFORE the previous one is out of order.
			value.start_ms < previousStartMs ||
			typeof value.text !== 'string' ||
			!value.text.trim()
		) {
			throw new Error(`lyrics line ${index} is invalid`);
		}
		previousStartMs = value.start_ms;
		return { start_ms: value.start_ms, text: value.text };
	});
	return { stable_id: stableId, source: lyrics.source, lines };
}

/** GET cached line-synced lyrics. A 404 is the explicit no-lyrics state. */
export async function fetchTrackLyrics(stableId: string): Promise<TrackLyrics | null> {
	// Spec 4b: a stick track has no lyrics route, so it is the no-lyrics state.
	if (isUsbTrackId(stableId) || optionalResources(stableId).lyrics === false) return null;
	try {
		return _parseTrackLyrics(
			await _fetchJson<unknown>(`/api/v1/tracks/${encodeURIComponent(stableId)}/lyrics`),
			stableId
		);
	} catch (error) {
		if (error instanceof RbApiError && error.status === 404) return null;
		throw error;
	}
}

async function _putJson<T>(path: string, body: unknown, ifMatch?: string): Promise<T> {
	const r = await fetch(`${RB_API_BASE}${path}`, {
		method: 'PUT',
		headers: {
			'Content-Type': 'application/json',
			Accept: 'application/json',
			...(ifMatch === undefined ? {} : { 'If-Match': ifMatch })
		},
		body: JSON.stringify(body)
	});
	if (!r.ok) await _throwRbApiError(r);
	return (await r.json()) as T;
}

async function _deleteRequest<T>(path: string, ifMatch?: string): Promise<T> {
	const r = await fetch(`${RB_API_BASE}${path}`, {
		method: 'DELETE',
		...(ifMatch === undefined ? {} : { headers: { 'If-Match': ifMatch } })
	});
	if (!r.ok) await _throwRbApiError(r);
	return (await r.json()) as T;
}

// --------------------------------------------- /anlz vocals (SPIKE-B1/B2)
// Shared contract point 5: GET /tracks/{sid}/anlz gains field "vocals",
// exactly one of the four states in ./vocals. The UI states are MANDATORY
// (bars / analyzed-no-vocals / not-analyzed) - bars are never rendered
// from anything but real regions. 'demucs' is the SPIKE-B2 local
// detection fallback (private-path-redacted) merged server-side when
// PVDI is absent; 'not_analyzed' now means NEITHER source exists.

export { parseVocals, vocalsOf } from './vocals';
export type { AnlzWithVocals, VocalRegion, Vocals } from './vocals';

// ------------------------------------- preview strips (SPIKE-A1/A2)
// Shared contract point 1: listing rows carry preview_b64 (base64 of
// 120 cols x 3 bytes [low, mid, hi], uint8 0..127, peak-downsampled from
// the ANLZ .2EX PWV6 1200-col data) + preview_max (per-track max band
// value for clamp-normalisation - NEVER divide by 127, A1 gotcha 3).

const PREVIEW_COLS = 120;
const PREVIEW_BYTES = PREVIEW_COLS * 3;

/** Decoded, render-ready preview strip for one track row. */
export interface PreviewStripData {
	/** Always 120 (contract-fixed). */
	cols: number;
	/** 360 bytes interleaved [low, mid, hi] per column. */
	bands: Uint8Array;
	/** Per-track normalisation divisor (server-computed max band value). */
	max: number;
}

/** The strip, vocals and cover verdict of up to 200 rows in view (LIBM-172). Never a
 * decode: null is "nothing on disk yet"; `pending` ids are being written. */
export async function fetchRowAssets(ids: string[]) {
	return unwrap(api.POST('/api/v1/library/row-assets', { body: { ids } }));
}

export type LibraryStructureSection = components['schemas']['StructureSectionOut'];

/** One track's structure column payload from GET /library/structure (STRUCTUI-16242). */
export type LibraryStructureSummary = components['schemas']['StructureSummaryOut'];

/** Batch structure summaries for visible library rows. null per id = no usable sidecar. */
export async function fetchLibraryStructure(
	ids: string[]
): Promise<Record<string, LibraryStructureSummary | null>> {
	const body = await unwrap(
		api.GET('/api/v1/library/structure', { params: { query: { ids: ids.join(',') } } })
	);
	return body.structures;
}

/** Decode one row's preview pair. null preview_b64 = the real "no ANLZ
 * preview" state (fallback chain PWV6 -> PWV4 -> PWAV -> null exhausted)
 * and renders the explicit dash - never an invented strip. Any half-set
 * pair or wrong byte count is a contract violation and throws. */
export function decodePreviewStrip(
	preview_b64: string | null,
	preview_max: number | null
): PreviewStripData | null {
	if (preview_b64 === null) {
		if (preview_max !== null) {
			throw new Error('preview contract violation: preview_max set while preview_b64 is null');
		}
		return null;
	}
	if (preview_max === null) {
		throw new Error('preview contract violation: preview_b64 set while preview_max is null');
	}
	const bin = atob(preview_b64);
	if (bin.length !== PREVIEW_BYTES) {
		throw new Error(
			`preview_b64 decodes to ${bin.length} bytes - expected ${PREVIEW_BYTES} ` +
				`(${PREVIEW_COLS} cols x 3 bands)`
		);
	}
	const bands = new Uint8Array(PREVIEW_BYTES);
	let observedMax = 0;
	for (let i = 0; i < PREVIEW_BYTES; i++) {
		const v = bin.charCodeAt(i);
		bands[i] = v;
		if (v > observedMax) observedMax = v;
	}
	if (observedMax > 0 && preview_max <= 0) {
		throw new Error('preview contract violation: non-zero band data with preview_max <= 0');
	}
	return { cols: PREVIEW_COLS, bands, max: preview_max };
}

/** True when two decoded strips would render the same row artwork. */
export function previewStripsEqual(
	a: PreviewStripData | null,
	b: PreviewStripData | null
): boolean {
	if (a === b) return true;
	if (a === null || b === null) return false;
	if (a.cols !== b.cols || a.max !== b.max || a.bands.length !== b.bands.length) return false;
	for (let i = 0; i < a.bands.length; i += 1) {
		if (a.bands[i] !== b.bands[i]) return false;
	}
	return true;
}

// ------------------------------- hydrated listings (contract 1, 2, 4)
// NOTE two contract-vs-convention bindings (flag to integrator if the
// backend chose differently): the contract lists "duration" and
// "comments"; per its own "follow existing models.py conventions" rule
// this client binds duration -> duration_ms (models.py TrackOut) and
// keeps comments verbatim (genre/comments are new browser-row fields,
// not TrackOut.notes).

/** One full track row from the hydrated playlist detail (contract 4). */
/** Browser Stems column: V=vocals, I=bass+other, D=drums. From listing hydrate. */
export type StemSummary =
	| { status: 'none' }
	| { status: 'invalid'; error?: string }
	| {
			status: 'ready';
			model: string | null;
			preset: string | null;
			overlap: number | null;
			shifts: number | null;
			format: string;
			total_bytes: number;
			groups: Record<string, { bytes: number; parts: string[] }>;
	  };

export function parseStemSummary(raw: unknown): StemSummary {
	if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
		throw new Error('stems summary must be an object');
	}
	const s = raw as { status?: unknown };
	if (s.status === 'none') return { status: 'none' };
	if (s.status === 'invalid') {
		const err = (raw as { error?: unknown }).error;
		return typeof err === 'string' ? { status: 'invalid', error: err } : { status: 'invalid' };
	}
	if (s.status !== 'ready') {
		throw new Error(`stems summary: unknown status ${JSON.stringify(s.status)}`);
	}
	const r = raw as Record<string, unknown>;
	if (typeof r.format !== 'string' || typeof r.total_bytes !== 'number') {
		throw new Error('stems summary ready row missing format/total_bytes');
	}
	if (typeof r.groups !== 'object' || r.groups === null) {
		throw new Error('stems summary ready row missing groups');
	}
	return raw as StemSummary;
}

/** OFFLOAD: this machine's cloud offload state for a row (spec e8da14b8). */
export interface OffloadWire {
	state: 'local' | 'uploading' | 'offloaded' | 'restoring' | 'temporary';
	restore_mode: 'temporary' | 'permanent' | null;
	offloaded_at: string | null;
	restored_at: string | null;
	expires_at: string | null;
	last_played_at: string | null;
	bytes_offloaded: number;
	error: string | null;
}

export interface CloudTransferWire {
	direction: 'upload' | 'download';
	bytes_transferred: number;
	/** Null only when the production transfer source cannot report a total. */
	bytes_total: number | null;
}

export interface PlaylistTrackRowWire {
	stable_id: string;
	/** v13 membership row id; playlist detail only (LIBM-21). */
	item_id?: string | null;
	edit_id?: string | null;
	in_ms?: number | null;
	out_ms?: number | null;
	fx?: Record<string, unknown> | null;
	edit_label?: string | null;
	created_by?: string | null;
	is_edit?: boolean;
	valid?: boolean;
	title: string | null;
	artist: string | null;
	/** LIBUX-13747: the Album column; absent on payloads older than the field. */
	album?: string | null;
	/** LIBUX-13803: the Date Added column, YYYY-MM-DD; absent on older payloads. */
	date_added?: string | null;
	/** Issue #10029: the Year and Label columns from file tags; absent on older payloads. */
	year?: number | null;
	label?: string | null;
	/** LIBUX-13845: the Last Played column's timestamp; absent on older payloads. */
	last_played_at?: string | null;
	/** LIBUX-16794: the Source column; absent on older payloads. */
	sources?: TrackSourceWire[];
	key: string | null;
	bpm: number | null;
	rating: number | null;
	/** Rekordbox ColorID 1..8; absent or null means no colour. */
	color_id?: number | null;
	/** Custom tags on the listing row when the backend sends them. */
	tags?: readonly string[];
	energy: number | null;
	energy_source: 'mik' | 'user' | null;
	energy_reason: string;
	key_status?: 'ok' | 'failed' | 'missing' | 'available-not-selected';
	key_reason?: string | null;
	key_guess?: string | null;
	key_guess_confidence?: number | null;
	key_source?: string | null;
	bpm_status?: 'ok' | 'failed' | 'missing' | 'available-not-selected' | 'too_short' | 'no_pulse';
	bpm_reason?: string | null;
	bpm_source?: string | null;
	bpm_method?: string | null;
	bpm_confidence?: number | null;
	bpm_confidence_error?: string | null;
	/** GRID-OCTAVE-02: our tempo and Mixed In Key's disagree and no pick is stored. */
	bpm_disputed?: boolean;
	/** Both tempos, ours first, whenever they disagree. */
	bpm_alternatives?: BpmAlternative[];
	bpm_pick?: BpmAlternativeSource | null;
	loudness_status?: 'ok' | 'failed' | 'missing' | 'available-not-selected';
	loudness_reason?: string | null;
	duration_ms: number | null;
	genre: string | null;
	/** When genre is null, names why (no file tag, no rekordbox genre, etc.). */
	genre_reason?: string | null;
	/** GENRE-04: which provider the shown genre came from. */
	genre_source?: string | null;
	/** LIBUX-06: canonical family slug for the shown genre, when one matches. */
	genre_family?: string | null;
	genre_family_color?: string | null;
	/** GENRE-02: a JEV genre-family guess, served only while genre is empty. */
	genre_guess?: GenreGuess | null;
	comments: string | null;
	etag: string;
	preview_b64: string | null;
	preview_max: number | null;
	file_availability: FileAvailabilityStatus;
	file_exists: boolean | null;
	/** Location the listing probed. Optional on older payloads. */
	file_path?: string | null;
	is_streaming: boolean;
	/** LIBUX-07: our own audio in non-local storage. Optional for older payloads. */
	is_remote?: boolean;
	/** LIBUX-13: a recorded remote copy, including when local audio also exists. */
	has_remote_copy: boolean;
	/** CHROME-03: remote stem bundle index membership on the listing wire. */
	remote_stem_status?: 'ready' | 'not-run' | 'unknown';
	/** Issue #11290: upfront deck-load refusal, or null when loadable on this host. */
	deck_load_refusal?: 'streaming' | 'cloud_policy_unconfigured' | null;
	/** LIBUX-13: present only while this engine process is moving real bytes. */
	cloud_transfer: CloudTransferWire | null;
	/** OFFLOAD: null when never offloaded here. Optional for older payloads. */
	offload?: OffloadWire | null;
	/** Unmatched Spotify placeholder row (light green). Optional for older payloads. */
	spotify_pending?: boolean;
	/** CHROME-02: the streaming service for a streaming row, from the row's own
	 * path (null when not streaming). Optional for older payloads. */
	streaming_provider?: 'spotify' | 'tidal' | 'soundcloud' | 'unknown' | null;
	quality: TrackQuality;
	play_count: number;
	/** Same four-status vocals as /anlz - drives PreviewStrip blue bars. */
	vocals: Vocals;
	/** Demucs bundle summary for the Stems column (V/I/D). */
	stems: StemSummary;
	/** Whether GET /tracks/{sid}/rb-meta can resolve for this track. False
	 * for a locally imported or djay-only track, whose rb-meta 404s BY
	 * CONTRACT - the browser skips the lazy per-row fetch rather than
	 * provoke a 404 the console logs unsuppressably on every visible row. */
	has_rb_mapping: boolean;
	artwork_available: boolean | null;
	artwork_status: 'ok' | 'no_image_path' | 'unresolved' | 'file_missing';
	lyrics?: LyricsRowSummary | null;
	/** Stored beatgrid verdict (GRIDFLAG-02). Optional for older payloads. */
	grid_quality?: GridQualityRow | null;
	/** PLAY-5884: usable beat grid, playlist-tracks page only; null or absent when unknown. */
	has_beatgrid?: boolean | null;
	/** Row strip tempo curve (TEMPOROW-8874c); null when steady or never judged. Optional for older payloads. */
	tempo_curve?: TempoCurveData | null;
	is_remix?: boolean | null;
	is_radio_edit?: boolean | null;
	/** NOWP-11487: optional on older payloads until every list row carries the flag. */
	tracklist_hidden?: boolean;
}

/** `tracks` is Omit-ed off `PlaylistDetail` rather than narrowed, because the
 * two rows have DRIFTED: the schema's `TrackRowOut.spotify_pending` is a
 * required boolean (a pydantic default, so always on the wire) while this
 * module's `PlaylistTrackRowWire` still spells it optional for older payloads.
 * Closing that gap is api-rb's own call, so the drift is recorded here rather
 * than silently widened. */
export interface PlaylistDetailHydrated extends Omit<PlaylistDetail, 'tracks'> {
	/** Full rows in membership order - kills the per-row GET fan-out. */
	tracks: PlaylistTrackRowWire[];
}

/** GET /playlists/{id} with the hydrated track rows. Throws when the
 * tracks array is absent (backend contract point 4 not met). */
export async function getPlaylistHydrated(id: string): Promise<PlaylistDetailHydrated> {
	const detail = await _fetchJson<PlaylistDetailHydrated>(
		`/api/v1/playlists/${encodeURIComponent(id)}`
	);
	if (!Array.isArray(detail.tracks)) {
		throw new Error(
			`playlist ${id}: detail payload has no "tracks" array - backend contract point 4 not met`
		);
	}
	return detail;
}

// -------------------------------------------- global search (global-fts5-search)
// Whole-collection search (bm25-ranked FTS5 over title/artist/genre/comments/
// custom tags), as opposed to the browser's default within-pane client filter.

/** One search hit: the same hydrated row shape as a playlist-detail track
 * row, plus an excerpt of what matched. */
export interface SearchHitWire extends Omit<PlaylistTrackRowWire, 'lyrics' | 'grid_quality'> {
	lyrics?: LyricsRowSummary | null;
	grid_quality?: GridQualityRow | null;
	match_context: string;
	match_provenance: SearchHit['match_provenance'];
}
export type SearchResultsWire = Omit<SearchResults, 'items'> & {
	items: SearchHitWire[];
};

function _legacyLyricsSummary(raw: SearchHit['lyrics']): LyricsRowSummary | null {
	if (raw === null || raw === undefined) return null;
	if (
		raw.effective !== 'vocal' &&
		raw.effective !== 'sparse' &&
		raw.effective !== 'no-lyrics' &&
		raw.effective !== 'unknown'
	) {
		throw new Error(`lyrics summary has unknown effective state ${JSON.stringify(raw.effective)}`);
	}
	if (typeof raw.has_words !== 'boolean') {
		throw new Error('lyrics summary has invalid has_words');
	}
	return {
		effective: raw.effective,
		n_words: raw.n_words ?? null,
		has_words: raw.has_words,
		n_lines: raw.n_lines ?? null,
		pct_witness_red: raw.pct_witness_red ?? null,
		source: raw.source ?? null,
		language_iso3: raw.language_iso3 ?? null,
		override: raw.override ?? null
	};
}

function _legacyGridQuality(raw: SearchHit['grid_quality']): GridQualityRow | null {
	if (raw === null || raw === undefined) return null;
	return {
		grid_class: raw.grid_class,
		reason: raw.reason ?? null,
		dismissed: raw.dismissed,
		message: raw.message ?? null,
		tempo:
			raw.tempo === null || raw.tempo === undefined
				? null
				: {
						verdict: raw.tempo.verdict,
						largest_change_pct: raw.tempo.largest_change_pct,
						change_count: raw.tempo.change_count,
						text: raw.tempo.text,
						tone: raw.tempo.tone,
						title: raw.tempo.title
					}
	};
}

function _legacySearchHit(item: SearchHit): SearchHitWire {
	return {
		...item,
		cloud_transfer:
			item.cloud_transfer === null || item.cloud_transfer === undefined
				? null
				: { ...item.cloud_transfer, bytes_total: item.cloud_transfer.bytes_total ?? null },
		offload:
			item.offload === null || item.offload === undefined
				? null
				: {
						...item.offload,
						restore_mode: item.offload.restore_mode ?? null,
						offloaded_at: item.offload.offloaded_at ?? null,
						restored_at: item.offload.restored_at ?? null,
						expires_at: item.offload.expires_at ?? null,
						last_played_at: item.offload.last_played_at ?? null,
						error: item.offload.error ?? null
					},
		lyrics: _legacyLyricsSummary(item.lyrics),
		grid_quality: _legacyGridQuality(item.grid_quality),
		vocals: parseVocals(item.vocals),
		stems: parseStemSummary(item.stems)
	};
}

/** GET /search - whole-collection search, not scoped to the active pane. */
export async function searchCollection(params: SearchCollectionParams): Promise<SearchResultsWire> {
	try {
		const result = await searchCollectionApi(params);
		return {
			...result,
			items: result.items.map(_legacySearchHit)
		};
	} catch (error) {
		if (error instanceof ApiError) {
			throw new RbApiError(error.status, error.code, error.message, error.body);
		}
		throw error;
	}
}

// -------------------------------------------- lyric-only search (Part 3 of #935, #1344)
// Matches cached synced lyrics only (never title/artist/genre/tags), over the
// durable background index Part 2 builds. Rendered below a divider AFTER the
// whole-collection search above settles - see LyricSearchResults.svelte.
//
// Reuses SearchHitWire/SearchResultsWire rather than declaring a
// near-identical sibling: a hit is a hydrated track row plus an excerpt of
// what matched either way. Here `match_context` is the one lyric line that
// best carries the query, never the full transcript or a bare title.

/** GET /lyrics/search - lyric-only search, not scoped to the active pane. */
export async function searchLyrics(params: {
	q: string;
	limit?: number;
	offset?: number;
}): Promise<SearchResultsWire> {
	const qs = new URLSearchParams({ q: params.q });
	if (params.limit !== undefined) qs.set('limit', String(params.limit));
	if (params.offset !== undefined) qs.set('offset', String(params.offset));
	return _fetchJson<SearchResultsWire>(`/api/v1/lyrics/search?${qs.toString()}`);
}

/** PlaylistSummary + contract point 2's available_count. */
export interface PlaylistSummaryHydrated extends PlaylistSummary {
	/** Tracks whose audio file exists on disk (bulk-stat pass, cached). */
	available_count: number;
}

/** GET /playlists with per-row available_count validated present. */
export async function listPlaylistsHydrated(opts?: {
	fast?: boolean;
}): Promise<PlaylistSummaryHydrated[]> {
	const qs = opts?.fast === true ? '?availability=skip' : '';
	const lists = await _fetchJson<PlaylistSummaryHydrated[]>(`/api/v1/playlists${qs}`);
	for (const p of lists) {
		if (
			typeof p.available_count !== 'number' ||
			!Number.isInteger(p.available_count) ||
			p.available_count < -1 ||
			p.available_count > p.track_count
		) {
			throw new Error(
				`playlist ${p.playlist_id}: invalid available_count - backend contract point 2 not met`
			);
		}
		if (opts?.fast === true) {
			if (p.available_count !== -1) {
				throw new Error(`playlist ${p.playlist_id}: fast list must return available_count=-1`);
			}
			continue;
		}
		if (p.available_count < 0) {
			throw new Error(
				`playlist ${p.playlist_id}: strict list must not return skipped available_count`
			);
		}
	}
	return lists;
}

export interface PlaylistTracksPageHydrated {
	tracks: PlaylistTrackRowWire[];
	total: number;
	next_offset: number | null;
}

/** GET /playlists/{id}/tracks with membership ETag (PERF-UI-05). */
export async function listPlaylistTracksPage(
	playlistId: string,
	params: { limit: number; offset: number }
): Promise<{ page: PlaylistTracksPageHydrated; etag: string }> {
	const qs = new URLSearchParams({
		limit: String(params.limit),
		offset: String(params.offset)
	});
	const path = `/api/v1/playlists/${encodeURIComponent(playlistId)}/tracks?${qs.toString()}`;
	const init: RequestInit = { headers: { Accept: 'application/json' } };
	const r = await fetch(`${RB_API_BASE}${path}`, init);
	if (!r.ok) await _throwRbApiError(r);
	const etag = r.headers.get('etag');
	if (!etag) {
		// The page body is never read on this path: release it before throwing.
		releaseBody(r);
		throw new Error(`playlist ${playlistId}: tracks page response carries no ETag header`);
	}
	const page = (await r.json()) as PlaylistTracksPageHydrated;
	if (!Array.isArray(page.tracks) || typeof page.total !== 'number') {
		throw new Error(`playlist ${playlistId}: tracks page payload malformed`);
	}
	return { page, etag };
}

/** Validated generated-contract summary of playable and broken library rows. */
export type ReconcileSummary = components['schemas']['ReconcileSummary'];

/** A cached read answers from the last scan in milliseconds; past this the
 * Library health dot goes grey "unknown" instead of waiting on a request that
 * may never answer. */
export const RECONCILE_SUMMARY_TIMEOUT_MS = 30_000;

/** The engine has not finished its first library scan, so it has no counts
 * yet (HEALTH-15). Not a failure and not a verdict: ask again shortly. */
export class ReconcileSummaryWarming extends Error {
	constructor(message: string) {
		super(message);
		this.name = 'ReconcileSummaryWarming';
	}
}

/** A summary that carries counts: what {@link getReconcileSummary} returns. */
export type ReconcileSummaryCounts = ReconcileSummary & {
	total_tracks: number;
	total_broken: number;
};

/** Fetch aggregate reconciliation counts without inventing a usable library state.
 *
 * Asks `cached` (HEALTH-15): the engine answers from its last library scan in
 * milliseconds, with `age_s` / `refreshing`, and never scans for this request.
 * Throws {@link ReconcileSummaryWarming} while the first scan is still running
 * (`computed_at` null, counts null). */
export async function getReconcileSummary(
	timeoutMs: number = RECONCILE_SUMMARY_TIMEOUT_MS
): Promise<ReconcileSummaryCounts> {
	const { signal, clear } = timeoutSignal(timeoutMs);
	let summary: ReconcileSummary;
	try {
		summary = await unwrap(
			api.GET('/api/v1/reconcile/summary', { params: { query: { cached: true } }, signal })
		);
	} catch (error: unknown) {
		if (signal.aborted) {
			throw new Error(`reconcile summary request timed out after ${timeoutMs / 1000} s`, {
				cause: error
			});
		}
		throw error;
	} finally {
		clear();
	}
	if (summary.computed_at === null) {
		throw new ReconcileSummaryWarming(
			summary.refresh_error
				? `the first library scan failed (${summary.refresh_error}); a new one is running`
				: "the engine's first library scan is still running"
		);
	}
	const { total_tracks, total_broken } = summary;
	if (
		typeof total_tracks !== 'number' ||
		typeof total_broken !== 'number' ||
		!Number.isInteger(total_tracks) ||
		!Number.isInteger(total_broken) ||
		total_tracks < 0 ||
		total_broken < 0 ||
		total_broken > total_tracks
	) {
		throw new Error('reconcile summary has invalid total_tracks or total_broken counts');
	}
	return { ...summary, total_tracks, total_broken };
}

/** Track listing item + contract point 1's per-row fields. STANDALONE-05
 * adds inline genre/genre_reason; CHROME-02 adds is_streaming and its
 * provider, so an unmapped streaming row needs no rb-meta to classify. The
 * row mapper also settles it from `file_availability === 'streaming'`
 * (issue #3934), so a payload whose flag disagrees still reads as streaming. */
/** GENRE-02 guess: never a tag, never written anywhere. */
export type GenreGuess = { family: string; confidence: number; source: 'jev' };

export type TrackListItemWire = Track & {
	/** LIBUX-13803: the Date Added column, YYYY-MM-DD; absent on older payloads. */
	date_added?: string | null;
	/** LIBUX-16794: the Source column; absent on older payloads. */
	sources?: TrackSourceWire[];
	edit_id?: string | null;
	in_ms?: number | null;
	out_ms?: number | null;
	fx?: Record<string, unknown> | null;
	edit_label?: string | null;
	created_by?: string | null;
	is_edit?: boolean;
	valid?: boolean;
	genre?: string | null;
	genre_reason?: string | null;
	/** GENRE-04: which provider the shown genre came from. */
	genre_source?: string | null;
	genre_family?: string | null;
	genre_family_color?: string | null;
	/** GENRE-02: a JEV genre-family guess, served only while genre is empty. */
	genre_guess?: GenreGuess | null;
	duration_ms?: number | null;
	/** STANDALONE-03: same status/reason fields playlist rows carry. */
	key_status?: 'ok' | 'failed' | 'missing' | 'available-not-selected';
	key_reason?: string | null;
	key_guess?: string | null;
	key_guess_confidence?: number | null;
	key_source?: string | null;
	bpm_status?: 'ok' | 'failed' | 'missing' | 'available-not-selected';
	bpm_reason?: string | null;
	bpm_source?: string | null;
	bpm_method?: string | null;
	bpm_confidence?: number | null;
	bpm_confidence_error?: string | null;
	/** GRID-OCTAVE-02: our tempo and Mixed In Key's disagree and no pick is stored. */
	bpm_disputed?: boolean;
	/** Both tempos, ours first, whenever they disagree. */
	bpm_alternatives?: BpmAlternative[];
	bpm_pick?: BpmAlternativeSource | null;
	loudness_status?: 'ok' | 'failed' | 'missing' | 'available-not-selected';
	loudness_reason?: string | null;
	energy: number | null;
	energy_source: 'mik' | 'user' | null;
	energy_reason: string;
	preview_b64: string | null;
	preview_max: number | null;
	file_availability: FileAvailabilityStatus;
	file_exists: boolean | null;
	/** LIBUX-07: our own audio in non-local storage. Optional for older payloads. */
	is_remote?: boolean;
	is_streaming: boolean;
	streaming_provider?: 'spotify' | 'tidal' | 'soundcloud' | 'unknown' | null;
	/** LIBUX-13: a recorded remote copy, including when local audio also exists. */
	has_remote_copy: boolean;
	/** CHROME-03: remote stem bundle index membership on the listing wire. */
	remote_stem_status?: 'ready' | 'not-run' | 'unknown';
	/** Issue #11290: upfront deck-load refusal, or null when loadable on this host. */
	deck_load_refusal?: 'streaming' | 'cloud_policy_unconfigured' | null;
	/** LIBUX-13: present only while this engine process is moving real bytes. */
	cloud_transfer: CloudTransferWire | null;
	/** OFFLOAD: null when never offloaded here. Optional for older payloads. */
	offload?: OffloadWire | null;
	quality: TrackQuality;
	play_count: number;
	vocals: Vocals;
	stems: StemSummary;
	/** See PlaylistTrackRowWire.has_rb_mapping - same flag, same purpose. */
	has_rb_mapping: boolean;
	artwork_available: boolean | null;
	artwork_status: 'ok' | 'no_image_path' | 'unresolved' | 'file_missing';
	lyrics?: LyricsRowSummary | null;
	/** Stored beatgrid verdict (GRIDFLAG-02). Optional for older payloads. */
	grid_quality?: GridQualityRow | null;
	is_remix?: boolean | null;
	is_radio_edit?: boolean | null;
	/** Issue #15393: title-fix enrichment state; absent when the row has no live proposal. */
	enrichment?: components['schemas']['TrackListingEnrichmentOut'] | null;
};

export interface TracksPageHydrated {
	items: TrackListItemWire[];
	next_cursor: string | null;
}

/** GET /tracks with the inline preview/file_exists fields (contract 1)
 * and the ?available filter (contract 3, default all). */
export async function listTracksHydrated(params: {
	limit?: number;
	cursor?: string | undefined;
	available?: 'all' | 'true' | 'false';
	tag?: string;
}): Promise<TracksPageHydrated> {
	const qs = Object.entries(params)
		.filter(([, v]) => v !== undefined && v !== null && v !== '')
		.map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
		.join('&');
	const page = await _fetchJson<TracksPageHydrated>(`/api/v1/tracks${qs === '' ? '' : '?' + qs}`);
	_assertListingRows(page.items);
	return {
		...page,
		items: page.items.map((item) => {
			const rating = normalizeRating(item.rating ?? null);
			if (rating === item.rating) return item;
			if (rating === null && item.rating == null) return item;
			if (rating === null) {
				const { rating: _removed, ...rest } = item;
				return rest as (typeof page.items)[number];
			}
			return { ...item, rating };
		})
	};
}

/** Fields a library index row leaves out (LIBM-172): per-row disk reads that
 * `POST /library/row-assets` serves for the rows in view. */
export type TrackIndexDeferredField =
	'preview_b64' | 'preview_max' | 'vocals' | 'artwork_available' | 'artwork_status' | 'stems';
/** Fields no library view reads off an index row; `GET /tracks/{sid}` serves them. */
type TrackIndexOmittedField =
	| 'provenance'
	| 'tags'
	| 'last_played_at'
	| 'tempo_pref'
	| 'created_at'
	| 'updated_at'
	| 'lyrics_available'
	| 'auto_cues_available'
	| 'stems_available';
/** Index rows also carry `comments`, which the Cmd K v2 bar searches collection-wide (CMDK-04). */
export type TrackIndexItemWire = Omit<
	TrackListItemWire,
	TrackIndexDeferredField | TrackIndexOmittedField
> &
	Pick<components['schemas']['TrackIndexItemOut'], 'comments'>;

export interface TrackIndexWire {
	revision: string;
	items: TrackIndexItemWire[];
}

/** GET /tracks/index: every listing row in one response (LIBM-171). `no-cache`
 * so the browser revalidates with the body ETag and a 304 costs no transfer. */
export async function fetchTrackIndex(): Promise<TrackIndexWire> {
	return _checkedIndex(await _fetchJson<TrackIndexWire>('/api/v1/tracks/index', 'no-cache'));
}

/** The track index body the browser's HTTP cache holds from an earlier load, with its ETag, read WITHOUT
 * asking the engine (`only-if-cached`); null when nothing is cached (PERF-MON16 round 10). */
export async function fetchCachedTrackIndex(): Promise<{
	wire: TrackIndexWire;
	etag: string;
} | null> {
	// The HTTP cache is a browser's; elsewhere (Node's fetch) only-if-cached would go to the network.
	if (typeof window === 'undefined') return null;
	let r: Response;
	try {
		r = await fetch(`${RB_API_BASE}/api/v1/tracks/index`, {
			headers: { Accept: 'application/json' },
			cache: 'only-if-cached',
			mode: 'same-origin'
		});
	} catch (err) {
		// `only-if-cached` rejects with a TypeError when nothing is cached or the engine is another origin.
		if (err instanceof TypeError) return null;
		throw err;
	}
	if (r.status === 504) return null; // Chromium answers an only-if-cached miss as 504
	if (!r.ok) await _throwRbApiError(r);
	const etag = r.headers.get('etag');
	if (etag === null) return null; // an entry without a validator cannot be revalidated: load as before
	return { wire: _checkedIndex(await r.json()), etag };
}

/** GET /tracks/index with `If-None-Match: etag`: null when the engine says the held copy is still current. */
export async function revalidateTrackIndex(etag: string): Promise<TrackIndexWire | null> {
	const r = await fetch(`${RB_API_BASE}/api/v1/tracks/index`, {
		headers: { Accept: 'application/json' },
		cache: 'no-cache'
	});
	if (!r.ok) await _throwRbApiError(r);
	// The browser answers the engine's 304 with its cached body as a 200, under the same ETag.
	if (r.headers.get('etag') === etag) {
		await r.body?.cancel();
		return null;
	}
	return _checkedIndex(await r.json());
}

function _checkedIndex(index: TrackIndexWire): TrackIndexWire {
	if (typeof index.revision !== 'string' || !Array.isArray(index.items)) {
		throw new Error('track index response has no revision or no items array');
	}
	_assertListingRows(index.items);
	return index;
}

function _assertListingRows(items: TrackIndexItemWire[]): void {
	for (const item of items) {
		if (
			item.file_availability !== 'AVAILABILITY_PENDING' &&
			typeof item.file_exists !== 'boolean'
		) {
			throw new Error(
				`track ${String(item.stable_id)}: listing row has no file_exists - ` +
					'backend contract point 1 not met'
			);
		}
		if (typeof item.file_availability !== 'string') {
			throw new Error(`track ${String(item.stable_id)}: listing row has no file_availability`);
		}
		// Loud, not falsy-defaulted: an absent flag would silently read as
		// 'no rekordbox mapping' and strip artwork off every row.
		if (typeof item.has_rb_mapping !== 'boolean') {
			throw new Error(
				`track ${String(item.stable_id)}: listing row has no has_rb_mapping - ` +
					'backend contract point 1 not met'
			);
		}
	}
}

// ------------------------------------------------- the 4 new endpoints

/** GET /tracks/{sid}/anlz - waveforms, beatgrid, cues, phrases + vocals.
 * points bounds and default come from GET /api/v1/settings (runtime policy).
 * Validates the contract's vocals field up front (and primes the
 * vocalsOf memo) so paint code can trust it.
 * Concurrent callers with the same sid+points share one in-flight fetch so
 * a library prefetch and a deck load do not double-hit the backend. */
const _inflightAnlz = new Map<string, Promise<AnlzWithVocals>>();

/** STRUCT-06: a fresh token per `sections` announcement, per track. The worker
 * can finish just after the server answered `pending`, so the announcement may
 * reach the browser BEFORE that answer. Every /anlz read goes through
 * `_sinceLastSections`, so an answer issued under an older token is asked
 * again, whichever path asked (prefetch, deck load, revalidation, hot-cue
 * refresh: discussion_r4252592662, r4253402266, r4253438671). */
const _sectionsAnnounced = new Map<string, object>();

/** Records a `sections` announcement for these tracks; /anlz answers still in
 * flight for them are re-asked when they settle. */
export function noteSectionsAnnounced(ids: readonly string[]): void {
	for (const id of ids) _sectionsAnnounced.set(id, {});
}

async function _sinceLastSections(
	stable_id: string,
	read: () => Promise<AnlzWithVocals>
): Promise<AnlzWithVocals> {
	for (;;) {
		const seen = _sectionsAnnounced.get(stable_id);
		const data = await read();
		if (seen === _sectionsAnnounced.get(stable_id)) return data;
	}
}

/**
 * #14914: one /anlz read that reuses the body kept in IndexedDB across
 * restarts (anlz-idb-cache.ts) when the server answers its ETag with a 304,
 * and keeps a fresh 200 body for the next launch. The server decides: the
 * kept body is never used without the 304. `bypassCache` (an authoritative
 * recheck) sends no ETag, so it always gets the full answer, which is kept.
 * USB stick tracks are not kept: their hot cues are session edits.
 */
async function _fetchAnlzRevalidated(
	stable_id: string,
	points: number | null,
	gen: number,
	bypassCache: boolean
): Promise<AnlzWithVocals> {
	const store = isUsbTrackId(stable_id) ? null : anlzPersistStore();
	const key = anlzPersistKey(stable_id, points);
	const kept = store === null || bypassCache ? null : await readPersistedAnlz(store, key);
	const headers: Record<string, string> = { Accept: 'application/json' };
	if (kept !== null) headers['If-None-Match'] = kept.etag;
	const r = await fetch(
		`${RB_API_BASE}${trackApiPath(stable_id, `/anlz?${anlzQuery(points, gen)}`)}`,
		{ headers, cache: 'no-store' }
	);
	if (r.status === 304 && kept !== null && store !== null) {
		void touchPersistedAnlz(store, key).catch(() => {});
		return JSON.parse(kept.body) as AnlzWithVocals;
	}
	if (!r.ok) await _throwRbApiError(r);
	const body = await r.text();
	const etag = r.headers.get('etag');
	if (store !== null && etag !== null) void persistAnlz(store, key, etag, body).catch(() => {});
	return JSON.parse(body) as AnlzWithVocals;
}

/** The daemon's selected source is authoritative and can outlive this
 * document, so the ordinary path never permits the browser's shared HTTP
 * cache to reuse an /anlz payload from another tab or a prior reload, whose
 * document-local generation might coincidentally be the same
 * (discussion_r3923593660): `cache: 'no-store'` and the `gen` cache-buster
 * (anlz-fetch-generation.ts) both apply unconditionally (the body kept across
 * restarts is used only on the server's 304, #14914), and `gen` stays
 * part of the in-flight key so a live source switch still splits concurrent
 * requests within this document.
 *
 * `bypassCache: true` additionally skips the in-flight de-dup below: an
 * authoritative recheck (a vendor mapping that may have landed after the
 * deck's own /anlz already served the empty local payload) must never be
 * handed a promise some unrelated in-flight call is already waiting on. */
export async function fetchAnlz(
	stable_id: string,
	points: number | null = defaultAnlzPoints(),
	bypassCache = false
): Promise<AnlzWithVocals> {
	const gen = currentAnlzFetchGeneration();
	const key = `${stable_id}:${points}:${gen}:${anlzTrackRevision(stable_id)}`;
	if (!bypassCache) {
		const existing = _inflightAnlz.get(key);
		if (existing !== undefined) return existing;
	}
	const pending = _sinceLastSections(stable_id, () =>
		_fetchAnlzRevalidated(stable_id, points, gen, bypassCache).then((data) =>
			_checkedAnlz(stable_id, data)
		)
	);
	if (bypassCache) return pending;
	const tracked = pending.finally(() => {
		if (_inflightAnlz.get(key) === tracked) _inflightAnlz.delete(key);
	});
	_inflightAnlz.set(key, tracked);
	return tracked;
}

/** Like {@link fetchAnlz}, but for the one caller (`refreshHotCues`,
 * audio-engine) that cannot accept a browser-HTTP-cache hit: the backend
 * marks a decoded /anlz response `private, no-cache` with an ETag over the
 * body (`rb_assets.py` `_CACHE_ANLZ`). That was `public, max-age=3600` when
 * this helper was written, and a plain `fetch` of the same URL inside the
 * hour could be satisfied from the HTTP cache with no round trip - "fresh" in
 * name only, right after the mutation it is meant to observe. `no-cache` now
 * forces a revalidation on every read, so the unconditional replay is gone;
 * `cache: 'reload'` additionally skips the conditional request, which keeps
 * this caller's guarantee independent of the server's cache-control policy
 * rather than resting on it. It re-primes the HTTP cache with the new
 * response, so ordinary reads right after this one still benefit from it. Deliberately bypasses the in-flight dedupe map above: an
 * ordinary in-flight `fetchAnlz` for the same key must not be handed this
 * stale-cache-tolerant promise, and vice versa.
 *
 * Includes the same `gen` cache-buster `fetchAnlz` reads (anlz-fetch-
 * generation.ts) so the URL it re-primes is the EXACT one an ordinary
 * `fetchAnlz` call issued after the same switch will request - without it,
 * this would prime a `gen`-less URL nothing else ever asks for, and every
 * subsequent read would still take a real round trip instead of benefiting
 * from this one. */
export async function fetchAnlzBypassingHttpCache(
	stable_id: string,
	points: number | null = defaultAnlzPoints()
): Promise<AnlzWithVocals> {
	return _sinceLastSections(stable_id, async () =>
		_checkedAnlz(
			stable_id,
			await _fetchJson<AnlzWithVocals>(
				trackApiPath(stable_id, `/anlz?${anlzQuery(points, currentAnlzFetchGeneration())}`),
				'reload'
			)
		)
	);
}

/** Validates the vocals contract (priming vocalsOf's memo), and for a stick
 * id also that the payload names that id: anlz-cache exempts stick payloads
 * from the analysis-source confirmation loop by `data.stable_id`, so a stick
 * payload stamped with any other id would make that loop spin (spec 4b). A
 * stick payload also carries this session's hot cue edits (decision 2), so
 * the waveform markers and the display loop match the pads. */
async function _checkedAnlz(stable_id: string, data: AnlzWithVocals): Promise<AnlzWithVocals> {
	vocalsOf(data);
	if (!isUsbTrackId(stable_id)) return data;
	if (data.stable_id !== stable_id) {
		throw new Error(`/anlz for ${stable_id} answered for ${data.stable_id}`);
	}
	return (await loadStickSessionEdits()).withSessionHotCues(stable_id, data);
}

/** GET /tracks/{sid} with `cache: 'reload'`, paired with
 * `fetchAnlzBypassingHttpCache` on analysis-source switches: the openapi
 * client's ordinary `getTrack` can otherwise replay a pre-switch row while
 * `/anlz` already reflects the new lane. */
export async function fetchTrackBypassingHttpCache(stable_id: string): Promise<Track> {
	return _fetchJson<Track>(trackApiPath(stable_id), 'reload');
}

/** GET /tracks/{sid}/rb-meta - vendor fields + file_exists/is_streaming flags. */
export async function fetchRbMeta(stable_id: string): Promise<RbMeta> {
	// Spec 4b: rb-meta is library vendor state; no stick route exists.
	refuseStickRead(stable_id, 'rb-meta');
	return _fetchJson<RbMeta>(`/api/v1/tracks/${encodeURIComponent(stable_id)}/rb-meta`);
}

/** GET /tracks/quality-ladder - the six venue rungs for the badge legend.
 * Fetched, never hardcoded: the ladder lives in audio_quality.py. */
export async function fetchQualityLadder(): Promise<QualityRung[]> {
	return _fetchJson<QualityRung[]>('/api/v1/tracks/quality-ladder');
}

// ------------------------------------------ hot-cue SAVE (djmdCue Kind 1-8)
// Write surface: apps/webui/server/rb_vendor.py save_hot_cue/clear_hot_cue.
// Slots beyond H (Kind 9-11) are unverified and never exposed here - the
// backend route param type rejects them with 422 before this client is
// even asked to serialize one.

/** GET /tracks/{sid}/hot-cues - all slots, including empty-slot ETags. A
 * stick track's slots carry this session's edits (decision 2). */
/** CUES-9967: a track's memory cues and loops plus the memory-loop revision. */
export interface MemoryCues {
	cues: AnlzCue[];
	revision: string;
	active: AnlzCue | null;
}

export async function fetchMemoryCues(stable_id: string): Promise<MemoryCues> {
	refuseStickRead(stable_id, 'fetch memory cues');
	return _fetchJson<MemoryCues>(`/api/v1/tracks/${encodeURIComponent(stable_id)}/memory-cues`);
}

/** CUES-9967: flag (or clear) the memory loop at `in_ms` as the track's one
 * active loop, under the If-Match revision from `fetchMemoryCues`. */
export async function setActiveMemoryLoop(
	stable_id: string,
	in_ms: number,
	active: boolean,
	revision: string
): Promise<MemoryCues> {
	refuseStickWrite(stable_id, 'set active memory loop');
	return _putJson<MemoryCues>(
		`/api/v1/tracks/${encodeURIComponent(stable_id)}/memory-cues/${in_ms}/active`,
		{ active },
		revision
	);
}

/** CUES-15649: rekordbox MEMORY, store a memory cue (or a memory loop with
 * `out_ms`) under the If-Match revision from `fetchMemoryCues`; a cue within
 * 10 ms of an existing one answers 409 MEMORY_CUE_EXISTS. */
export async function addMemoryCue(
	stable_id: string,
	in_ms: number,
	out_ms: number | null,
	revision: string
): Promise<MemoryCues> {
	refuseStickWrite(stable_id, 'add memory cue');
	const r = await fetch(
		`${RB_API_BASE}/api/v1/tracks/${encodeURIComponent(stable_id)}/memory-cues`,
		{
			method: 'POST',
			headers: {
				'Content-Type': 'application/json',
				Accept: 'application/json',
				'If-Match': revision
			},
			body: JSON.stringify(out_ms === null ? { in_ms } : { in_ms, out_ms })
		}
	);
	if (!r.ok) await _throwRbApiError(r);
	return (await r.json()) as MemoryCues;
}

/** CUES-15649: rekordbox DELETE, remove the memory cue or loop starting at `in_ms`. */
export async function deleteMemoryCue(
	stable_id: string,
	in_ms: number,
	revision: string
): Promise<MemoryCues> {
	refuseStickWrite(stable_id, 'delete memory cue');
	return _deleteRequest<MemoryCues>(
		`/api/v1/tracks/${encodeURIComponent(stable_id)}/memory-cues/${in_ms}`,
		revision
	);
}

/** CUES-16920: a convert's result, the cue in its new kind and both scopes' revisions. */
export interface CueConvertResult {
	slot: HotCueSlot;
	cue: AnlzCue;
	revision: string;
	memory_revision: string;
	reversal: { reversal_id: string };
}

async function _postConvert(
	path: string,
	revision: string,
	body?: object
): Promise<CueConvertResult> {
	const r = await fetch(`${RB_API_BASE}${path}`, {
		method: 'POST',
		headers: {
			...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
			Accept: 'application/json',
			'If-Match': revision
		},
		...(body === undefined ? {} : { body: JSON.stringify(body) })
	});
	if (!r.ok) await _throwRbApiError(r);
	return (await r.json()) as CueConvertResult;
}

/** CUES-16920: move a slot's hot cue to a memory cue (a memory loop when it has an end). */
export async function hotCueToMemory(
	stable_id: string,
	slot: HotCueSlot,
	revision: string
): Promise<CueConvertResult> {
	refuseStickWrite(stable_id, 'convert hot cue to memory cue');
	return _postConvert(
		`/api/v1/tracks/${encodeURIComponent(stable_id)}/hot-cues/${slot}/to-memory`,
		revision
	);
}

/** CUES-16920: move the memory cue at in_ms into a hot cue slot; `replace` overwrites an occupied slot. */
export async function memoryCueToHotCue(
	stable_id: string,
	in_ms: number,
	slot: HotCueSlot,
	replace: boolean,
	revision: string
): Promise<CueConvertResult> {
	refuseStickWrite(stable_id, 'convert memory cue to hot cue');
	return _postConvert(
		`/api/v1/tracks/${encodeURIComponent(stable_id)}/memory-cues/${in_ms}/to-hot-cue`,
		revision,
		{ slot, replace }
	);
}

export async function fetchHotCueSlots(stable_id: string): Promise<HotCueSlotState[]> {
	const slots = await _fetchJson<HotCueSlotState[]>(trackApiPath(stable_id, '/hot-cues'));
	if (!isUsbTrackId(stable_id)) return slots;
	return (await loadStickSessionEdits()).withSessionHotCueSlots(stable_id, slots);
}

/** Set a track's rating and answer the rating now in effect. A library track
 * fetches a fresh ETag, then PATCHes with If-Match (a ConflictError carries the
 * current row). A stick track's rating is a session edit with no request (USB
 * Play spec decision 2). */
export async function saveTrackRating(stable_id: string, next: number): Promise<number | null> {
	if (isUsbTrackId(stable_id)) {
		(await loadStickSessionEdits()).setSessionRating(stable_id, next);
		return normalizeRating(next);
	}
	const etag = (await getTrack(stable_id)).etag;
	return normalizeRating(
		(await patchTrack(stable_id, etag, { rating: next })).track.rating ?? null
	);
}

/** CAS-save. The required revision comes from fetchHotCueSlots, and the
 * response carries a server-authoritative one-time undo token. */
export async function saveHotCue(
	stable_id: string,
	slot: HotCueSlot,
	in_ms: number,
	revision: string,
	comment?: string | null,
	out_ms: number | null = null
): Promise<HotCueMutation> {
	// Spec 4b and decision 2: a stick track's cue edit stays in this session and makes no request.
	if (isUsbTrackId(stable_id)) {
		return (await loadStickSessionEdits()).saveSessionHotCue(
			stable_id,
			slot,
			in_ms,
			revision,
			comment ?? null,
			out_ms
		);
	}
	// out_ms set = a loop hot cue (HOTCUE-LOOP-01); null = a point cue.
	return _putJson<HotCueMutation>(
		`/api/v1/tracks/${encodeURIComponent(stable_id)}/hot-cues/${slot}`,
		{ in_ms, out_ms, comment: comment ?? null },
		revision
	);
}

/** CAS-clear with an explicit server-authoritative undo token. */
export async function clearHotCue(
	stable_id: string,
	slot: HotCueSlot,
	revision: string
): Promise<HotCueMutation> {
	// Spec 4b and decision 2: a stick track's cue edit stays in this session and makes no request.
	if (isUsbTrackId(stable_id))
		return (await loadStickSessionEdits()).clearSessionHotCue(stable_id, slot, revision);
	return _deleteRequest<HotCueMutation>(
		`/api/v1/tracks/${encodeURIComponent(stable_id)}/hot-cues/${slot}`,
		revision
	);
}

/** Explicitly consume a server-created reversal token to undo one mutation. */
export async function restoreHotCue(
	stable_id: string,
	slot: HotCueSlot,
	revision: string,
	reversal_id: string
): Promise<HotCueMutation> {
	// Spec 4b and decision 2: a stick track's cue edit stays in this session and makes no request.
	if (isUsbTrackId(stable_id)) {
		return (await loadStickSessionEdits()).restoreSessionHotCue(
			stable_id,
			slot,
			revision,
			reversal_id
		);
	}
	return _putJson<HotCueMutation>(
		`/api/v1/tracks/${encodeURIComponent(stable_id)}/hot-cues/${slot}/restore`,
		{ reversal_id },
		revision
	);
}

// ------------------------------------------ transition-in cue (AGENT-51)
// One per track, kind 'transition_in' in the own cue store: where the user
// expects an incoming transition to land. The engine snaps it to the nearest
// downbeat of the grid /anlz serves. CLI: `opendj track transition-in`.

export type TransitionInCue = { kind: 'transition_in'; in_ms: number };
export type TransitionInSet = { cue: TransitionInCue; requested_ms: number; bar: number };

/** PUT /tracks/{sid}/transition-in: set (or move) the cue at a track time. */
export async function setTransitionInCue(
	stable_id: string,
	in_ms: number
): Promise<TransitionInSet> {
	refuseStickWrite(stable_id, 'set transition-in cue');
	return _putJson<TransitionInSet>(
		`/api/v1/tracks/${encodeURIComponent(stable_id)}/transition-in`,
		{
			in_ms: Math.max(0, Math.round(in_ms))
		}
	);
}

/** URL for GET /tracks/{sid}/artwork: see artwork-url.ts, its leaf home. */
export { artworkUrl };

/** Human label for rb_meta.artwork_status when the art cell is empty.
 *
 * `ok`, null and undefined are all "no label", and undefined is the common
 * case rather than a defensive one: RbMetaOut (apps/webui/server/routes/
 * rb_assets.py) does not carry artwork_status at all, so every live row
 * arrives here without it. Anything OUTSIDE the declared union is a server
 * that grew a fifth status without telling the client, and that throws. */
export function artworkStatusLabel(
	status: 'ok' | 'no_image_path' | 'unresolved' | 'file_missing' | null | undefined
): string | null {
	switch (status) {
		case 'no_image_path':
			return 'no artwork path in library';
		case 'unresolved':
			return 'artwork path unresolved';
		case 'file_missing':
			return 'artwork file missing';
		case 'ok':
		case null:
		case undefined:
			return null;
		default: {
			const _exhaustive: never = status;
			throw new Error(`unhandled artwork status: ${String(_exhaustive)}`);
		}
	}
}

/** URL for GET /tracks/{sid}/audio (Range-capable stream). */
export function audioUrl(stable_id: string): string {
	return `${RB_API_BASE}${trackApiPath(stable_id, '/audio')}`;
}

/** Fetch the full audio file as an ArrayBuffer for decodeAudioData.
 * Throws RbApiError on AUDIO_FILE_MISSING / AUDIO_IS_STREAMING_URI /
 * TRACK_NOT_FOUND - the audio engine surfaces these, never plays silence. */
export async function fetchAudioArrayBuffer(
	stable_id: string,
	signal?: AbortSignal
): Promise<ArrayBuffer> {
	const r = await fetch(audioUrl(stable_id), signal === undefined ? undefined : { signal });
	if (!r.ok) await _throwRbApiError(r);
	return r.arrayBuffer();
}

// ------------------------------------------------ precomputed Demucs stems

export const DEMUCS_STEM_PARTS = ['vocals', 'drums', 'bass', 'other'] as const;
export type DemucsStemPart = (typeof DEMUCS_STEM_PARTS)[number];

/** Part names across every layout. `instrumental` is RoFormer's single
 * not-vocals part, which already contains drums and bass. */
export const ALL_STEM_PARTS = ['vocals', 'drums', 'bass', 'other', 'instrumental'] as const;
export type StemPartName = (typeof ALL_STEM_PARTS)[number];

export const STEM_LAYOUT_PART_NAMES = {
	demucs4: ['vocals', 'drums', 'bass', 'other'],
	roformer2: ['vocals', 'instrumental']
} as const satisfies Record<string, readonly StemPartName[]>;

export type StemLayoutName = keyof typeof STEM_LAYOUT_PART_NAMES;

const _STEM_MEDIA_TYPES = ['audio/wav', 'audio/flac', 'audio/ogg', 'audio/mpeg'] as const;

export interface StemArtifactManifest {
	schema: 1;
	stable_id: string;
	source: 'demucs' | 'roformer';
	model: string;
	layout: StemLayoutName;
	sample_rate_hz: number;
	frame_count: number;
	channel_count: number;
	parts: Partial<Record<StemPartName, { media_type: (typeof _STEM_MEDIA_TYPES)[number] }>>;
}

export type StemArtifactProbe =
	| { status: 'ready'; manifest: StemArtifactManifest }
	| { status: 'unavailable'; error: string }
	// The server has the bundle in its R2 index and just started fetching it
	// (STEM_BUNDLE_HYDRATING). NOT settled: the same GET answers `ready` once
	// the download lands, so a caller must re-ask, never read this as "no stems".
	// `progress` is the fetch's file and byte count (STEM-45); null when the
	// server did not report one.
	| { status: 'hydrating'; error: string; progress: StemFetchProgress | null };

/** The hydrating envelope's progress, or null when absent. A present but
 * malformed progress rejects: a wrong count on the deck is worse than none. */
function _stemFetchProgress(raw: unknown): StemFetchProgress | null {
	if (raw === undefined || raw === null) return null;
	const progress = raw as Partial<StemFetchProgress>;
	for (const field of ['files_total', 'files_done', 'bytes_done'] as const) {
		const value = progress[field];
		if (typeof value !== 'number' || !Number.isInteger(value) || value < 0) {
			throw new Error(`stem hydration progress ${field} must be a non-negative integer`);
		}
	}
	return {
		files_total: progress.files_total as number,
		files_done: progress.files_done as number,
		bytes_done: progress.bytes_done as number
	};
}

function _validateStemManifest(raw: unknown, stableId: string): StemArtifactManifest {
	if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) {
		throw new TypeError('stem manifest must be an object');
	}
	const manifest = raw as Partial<StemArtifactManifest>;
	if (manifest.schema !== 1)
		throw new Error(`stem manifest schema must be 1, got ${String(manifest.schema)}`);
	if (manifest.stable_id !== stableId) {
		throw new Error(
			`stem manifest stable_id mismatch: expected ${stableId}, got ${String(manifest.stable_id)}`
		);
	}
	if (manifest.source !== 'demucs' && manifest.source !== 'roformer') {
		throw new Error(
			`stem manifest source must be demucs or roformer, got ${String(manifest.source)}`
		);
	}
	// Layout is REQUIRED: the part set is read from it, never guessed from the
	// keys, so a manifest that forgot to declare it is rejected rather than
	// silently treated as the 4-part default.
	if (manifest.layout !== 'demucs4' && manifest.layout !== 'roformer2') {
		throw new Error(
			`stem manifest layout must be demucs4 or roformer2, got ${String(manifest.layout)}`
		);
	}
	if (typeof manifest.model !== 'string' || manifest.model.trim() === '') {
		throw new Error('stem manifest model must be a non-empty string');
	}
	for (const field of ['sample_rate_hz', 'frame_count', 'channel_count'] as const) {
		const value = manifest[field];
		if (typeof value !== 'number' || !Number.isInteger(value) || value <= 0) {
			throw new Error(`stem manifest ${field} must be a positive integer`);
		}
	}
	if (
		typeof manifest.parts !== 'object' ||
		manifest.parts === null ||
		Array.isArray(manifest.parts)
	) {
		throw new Error('stem manifest parts must be an object');
	}
	const partKeys = Object.keys(manifest.parts).sort();
	const expectedPartKeys = [...STEM_LAYOUT_PART_NAMES[manifest.layout]].sort();
	if (
		partKeys.length !== expectedPartKeys.length ||
		partKeys.some((key, index) => key !== expectedPartKeys[index])
	) {
		throw new Error(
			`stem manifest parts must contain exactly ${expectedPartKeys.join(', ')} for ${manifest.layout}`
		);
	}
	for (const part of expectedPartKeys) {
		const media = manifest.parts[part]?.media_type;
		if (!(_STEM_MEDIA_TYPES as readonly string[]).includes(media as string)) {
			throw new Error(
				`stem manifest ${part} media_type must be one of ${_STEM_MEDIA_TYPES.join(', ')}`
			);
		}
	}
	return manifest as StemArtifactManifest;
}

/** Probe the optional precomputed artifact capability. A 404 or HTTP 200
 * unavailable envelope is published as explicit unavailable state; malformed
 * or broken artifacts still reject. */
export async function probeStemArtifact(stableId: string): Promise<StemArtifactProbe> {
	// Spec 4b: stick tracks have no stem bundle and no stems route.
	if (isUsbTrackId(stableId))
		return { status: 'unavailable', error: 'stick tracks have no stem bundle' };
	if (optionalResources(stableId).stems === false) {
		return { status: 'unavailable', error: 'no stem bundle advertised' };
	}
	try {
		const raw = await _fetchJson<unknown>(`/api/v1/tracks/${encodeURIComponent(stableId)}/stems`);
		if (
			typeof raw === 'object' &&
			raw !== null &&
			'status' in raw &&
			(raw as { status: unknown }).status === 'unavailable'
		) {
			const code =
				'code' in raw ? String((raw as { code: unknown }).code) : 'STEM_BUNDLE_NOT_FOUND';
			const message =
				'message' in raw ? String((raw as { message: unknown }).message) : 'no stem bundle';
			const hydrating =
				code === 'STEM_BUNDLE_HYDRATING' ||
				('hydrating' in raw && (raw as { hydrating: unknown }).hydrating === true);
			if (!hydrating) return { status: 'unavailable', error: `${code}: ${message}` };
			return {
				status: 'hydrating',
				error: `${code}: ${message}`,
				progress: _stemFetchProgress((raw as { progress?: unknown }).progress)
			};
		}
		return { status: 'ready', manifest: _validateStemManifest(raw, stableId) };
	} catch (error) {
		if (error instanceof RbApiError && error.status === 404) {
			return { status: 'unavailable', error: error.message };
		}
		throw error;
	}
}

export function stemAudioUrl(stableId: string, part: StemPartName): string {
	// Unreachable for a stick id (probeStemArtifact above never reports it ready).
	refuseStickRead(stableId, `stem ${part}`);
	return (
		`${RB_API_BASE}/api/v1/tracks/${encodeURIComponent(stableId)}/stems/` + encodeURIComponent(part)
	);
}

/** Fetch exactly the parts THIS layout declares. Fetching the fixed four
 * against a 2-part bundle would 404 on drums/bass/other and fail a load that
 * is actually fine. */
export async function fetchStemAudioArrayBuffers(
	stableId: string,
	layout: StemLayoutName = 'demucs4'
): Promise<Partial<Record<StemPartName, ArrayBuffer>>> {
	const entries = await Promise.all(
		STEM_LAYOUT_PART_NAMES[layout].map(async (part) => {
			const work = beginStemWork();
			try {
				const response = await fetch(stemAudioUrl(stableId, part), { signal: work.signal });
				if (!response.ok) await _throwRbApiError(response);
				return [part, await response.arrayBuffer()] as const;
			} finally {
				work.end();
			}
		})
	);
	return Object.fromEntries(entries) as Partial<Record<StemPartName, ArrayBuffer>>;
}

// --------------------------------------------- voice probe (text-command-entry)

/** POST /voice/probe response shape (apps/webui/server/routes/voice_probe.py). */
export interface VoiceProbeResult {
	transcript: string;
	intent: string | null;
	slots: Record<string, unknown>;
	blocked: boolean;
	reason: string | null;
	reply: string | null;
	client_action: 'browser_search' | null;
	probe_only: boolean;
}

/** Text-command entry: sends free text through the apps/voice grammar
 * parser (no mic, no daemon). Destructive intents (SAVE_CUE, RATE_TRACK)
 * come back with blocked: true and are never executed server-side. */
export async function probeVoiceCommand(text: string): Promise<VoiceProbeResult> {
	const r = await fetch(`${RB_API_BASE}/api/v1/voice/probe`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
		body: JSON.stringify({ text })
	});
	if (!r.ok) await _throwRbApiError(r);
	return (await r.json()) as VoiceProbeResult;
}

// ---------------------------------------------- stem separation tier ladder
// Backend: apps/webui/server/routes/stem_tiers.py, config: apps/stems/tiers.py.
// The ladder is LOCAL -> quick -> optimal -> delicious. `quick` currently ships
// NOT_APPLICABLE: it was measured and saves 0.7s over optimal, so it stays on
// the ladder to record that the gap was looked at, and renders inert.

export type StemTier = {
	key: string;
	name: string;
	where: 'local' | 'modal';
	preset_tag: string;
	model: string;
	overlap: number;
	shifts: number;
	gpu: string;
	purpose: string;
	evidence: string;
	evidence_strength: 'MEASURED' | 'PARTIAL' | 'UNMEASURED';
	availability: 'AVAILABLE' | 'NOT_APPLICABLE';
	unavailable_because: string;
	is_default: boolean;
	/** false when THIS engine refuses to spawn the tier (a Modal tier in the
	 * installed app); the menu hides it (INSTALL-32). */
	runnable_here: boolean;
	not_runnable_because: string | null;
};

export type StemTierEstimate = {
	tier: string;
	name: string;
	where: 'local' | 'modal';
	gpu: string;
	availability: string;
	unavailable_because: string;
	/** false means NOT BENCHMARKED. Render the reason, never a guessed number. */
	measured: boolean;
	seconds: number | null;
	usd: number | null;
	measured_at: string | null;
	n_tracks: number | null;
	r_squared: number | null;
	unavailable_reason: string | null;
};

export type StemJob = {
	job_id: string;
	stable_id: string;
	tier: string;
	state: 'running' | 'done' | 'failed';
	returncode: number | null;
	command: string;
	log_tail: string;
};

/** GET /stems/tiers - the ladder in render order, NOT_APPLICABLE rungs included. */
export async function fetchStemTiers(): Promise<StemTier[]> {
	return _fetchJson<StemTier[]>('/api/v1/stems/tiers');
}

/** GET /stems/estimate - every rung costed for one track, one round trip. */
export async function fetchStemEstimates(
	durationSeconds: number
): Promise<{ duration_s: number; tiers: StemTierEstimate[] }> {
	return _fetchJson(`/api/v1/stems/estimate?seconds=${encodeURIComponent(durationSeconds)}`);
}

/** POST /stems/generate - start a REAL separation. Returns a job to poll. */
export async function startStemGeneration(
	stable_id: string,
	tier: string
): Promise<{ job_id: string; tier: string; command: string; poll: string }> {
	const r = await fetch(`${RB_API_BASE}/api/v1/stems/generate`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
		body: JSON.stringify({ stable_id, tier })
	});
	if (!r.ok) await _throwRbApiError(r);
	return await r.json();
}

/** GET /stems/jobs/{id} - live state, including the real returncode. */
export async function fetchStemJob(job_id: string): Promise<StemJob> {
	return _fetchJson<StemJob>(`/api/v1/stems/jobs/${encodeURIComponent(job_id)}`);
}

// --------------------------------------------- vocal analysis trigger (PARITY-08)

export interface VocalsAnalyzeResult {
	claimed: string[];
	refused: Record<string, string>;
}

/** GET /vocals/{stable_id}/status - same four-status vocals contract as /anlz. */
export async function getVocalStatus(stable_id: string): Promise<Vocals> {
	const wire = await _fetchJson<{
		status: Vocals['status'];
		fps?: number | null;
		regions?: unknown[];
	}>(`/api/v1/vocals/${encodeURIComponent(stable_id)}/status`);
	return parseVocals(wire);
}

/** POST /vocals/analyze - derive vocals from an existing stem bundle (CPU,
 * no demucs). Refuses (not silently skips) any track outside the classifier's
 * `todo` category; check `result.refused[stable_id]` for the reason. */
export async function analyzeVocalsFromStems(stable_id: string): Promise<VocalsAnalyzeResult> {
	const r = await fetch(`${RB_API_BASE}/api/v1/vocals/analyze`, {
		method: 'POST',
		headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
		body: JSON.stringify({ stable_ids: [stable_id], mode: 'from-stems' })
	});
	if (!r.ok) await _throwRbApiError(r);
	return await r.json();
}
