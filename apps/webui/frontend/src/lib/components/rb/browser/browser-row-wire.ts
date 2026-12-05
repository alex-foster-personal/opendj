/**
 * Wire -> BrowserRow mapping for the library table (contract points 1 + 4).
 *
 * Moved out of BrowserPanel.svelte so the availability contract can be
 * tested on its own. PERF-RB-01 (issue #1037) made the server's disk truth a
 * budgeted, typed lane: `file_availability` is one of present / absent /
 * streaming / awaiting_volume / AVAILABILITY_PENDING, and `file_exists` is a
 * bool for every settled status and null ONLY while availability is pending.
 * The mapper enforces exactly that pairing: a pending row carries null
 * file_exists. Loading that row is refused (the load is not the probe);
 * null on a settled row, or a missing status, still fails loudly as a
 * broken backend contract rather than being guessed into "missing" or
 * "present".
 */

import {
	decodePreviewStrip,
	parseStemSummary,
	parseVocals,
	type FileAvailabilityStatus,
	type PlaylistTrackRowWire,
	type TrackIndexItemWire,
	type TrackListItemWire
} from '$lib/rb/api-rb';
import { normalizeRating } from '$lib/rating';
import { CLOUD_STEMS_ROW_TITLE, stemCellKind, type StemCellFacts } from '$lib/rb/stem-cell';
import { playFactsFromUnknown } from './last-played';
import type { BrowserRow, BrowserRowEnrichment } from './pane-contract.svelte';
import {
	cloudPolicyUpfrontRefusal,
	type DeckLoadRefusalWire
} from '$lib/rb/deck-load-failure-copy';
import {
	isNamedStreamingStatus,
	isStreamingAvailability,
	nameStreamingAvailability,
	streamingLoadRefusal,
	type StreamingRowFacts
} from './streaming-availability';

type DeckLoadRowFacts = StreamingRowFacts & {
	deck_load_refusal?: DeckLoadRefusalWire | null;
	offload?: { state: string } | null | undefined;
};

export type RemoteStemStatus = 'ready' | 'not-run' | 'unknown';

function parseRemoteStemStatus(value: unknown): RemoteStemStatus {
	if (value === 'ready' || value === 'not-run' || value === 'unknown') return value;
	return 'unknown';
}

function upfrontDeckLoadRefusal(row: DeckLoadRowFacts): string | null {
	const code = row.deck_load_refusal;
	if (code === 'streaming') return streamingLoadRefusal(row);
	if (code === 'cloud_policy_unconfigured') return cloudPolicyUpfrontRefusal();
	return null;
}

/**
 * The greyed library row and the Broken checkbox share this predicate.
 * True for no audio Open DJ can play: an absent file, an unchecked row
 * (`AVAILABILITY_PENDING`), or a streaming-service URI. Spotify placeholders,
 * a pulled stick, and awaiting-volume rows stay out.
 */
export function rowRendersUnavailable(
	row: DeckLoadRowFacts & {
		is_remote?: boolean | null;
		spotify_pending?: boolean | null;
		stable_id?: string;
		rb_meta?: { is_streaming?: boolean | null; folder_path?: string | null } | null;
	}
): boolean {
	if (row.spotify_pending === true) return false;
	// OFFLOAD: in the cloud on purpose, never a broken link (spec e8da14b8 veto 2).
	if (rowIsOffloaded(row)) return false;
	if (typeof row.stable_id === 'string' && row.stable_id.startsWith('spotify-pending:'))
		return false;
	if (upfrontDeckLoadRefusal(row) !== null) return true;
	if (isStreamingAvailability(row)) return true;
	if (row.file_availability === 'awaiting_volume') return false;
	if (row.is_remote === true) return false;
	return row.file_exists === false || row.file_availability === 'AVAILABILITY_PENDING';
}

/** OFFLOAD: the engine reports this row's audio in the cloud (a deck load downloads it first). */
export function rowIsOffloaded(row: { offload?: { state: string } | null | undefined }): boolean {
	return row.offload?.state === 'offloaded' || row.offload?.state === 'restoring';
}

export const OFFLOADED_REFUSAL =
	'offloaded to the cloud: load it onto a deck, or Download for 24h first';

/** Why this row must not reach a deck, or null when its audio is present. */
export function libraryAudioLoadRefusal(row: DeckLoadRowFacts): string | null {
	const upfront = upfrontDeckLoadRefusal(row);
	if (upfront !== null) return upfront;
	if (isStreamingAvailability(row)) return streamingLoadRefusal(row);
	if (rowIsOffloaded(row)) return OFFLOADED_REFUSAL;
	// A row that only says the file is on disk (no typed status yet) is loadable.
	// Pending and awaiting-volume stay refused until the status is present.
	if (
		row.file_exists === true &&
		(row.file_availability == null || row.file_availability === 'present')
	) {
		return null;
	}
	if (row.file_exists === false || row.file_availability === 'absent') {
		return 'cannot load: audio file missing on disk (broken link)';
	}
	return 'cannot load: audio on this machine has not been confirmed';
}

/** Row tooltip: the streaming sentence, the missing-file sentence, pending, or cloud-only stems. */
export function libraryRowHoverTitle(
	row: StreamingRowFacts & {
		file_exists: boolean | null;
		offload?: { state: string } | null | undefined;
	} & Partial<StemCellFacts>
): string | undefined {
	if (isStreamingAvailability(row)) return streamingLoadRefusal(row);
	if (rowIsOffloaded(row))
		return 'Offloaded to the cloud. Loading it onto a deck downloads it first.';
	if (row.file_exists === false) return 'cannot load: audio file missing on disk (broken link)';
	if (row.file_availability === 'AVAILABILITY_PENDING') {
		return 'cannot load: audio on this machine has not been confirmed';
	}
	if (row.stems !== undefined && stemCellKind({ ...row, stems: row.stems }) === 'cloud') {
		return CLOUD_STEMS_ROW_TITLE;
	}
	return undefined;
}

const FILE_AVAILABILITY_STATUSES: ReadonlySet<string> = new Set<FileAvailabilityStatus>([
	'present',
	'absent',
	'AVAILABILITY_PENDING',
	'streaming',
	'awaiting_volume'
]);

/** The row's availability pair, or null when the wire breaks the contract. */
export function wireAvailability(wire: {
	file_exists: unknown;
	file_availability: unknown;
}): Pick<BrowserRow, 'file_exists' | 'file_availability'> | null {
	const status = wire.file_availability;
	if (
		typeof status !== 'string' ||
		(!FILE_AVAILABILITY_STATUSES.has(status) && !isNamedStreamingStatus(status))
	) {
		return null;
	}
	const availability = status as FileAvailabilityStatus;
	if (availability === 'AVAILABILITY_PENDING') {
		return wire.file_exists === null
			? { file_exists: null, file_availability: availability }
			: null;
	}
	return typeof wire.file_exists === 'boolean'
		? { file_exists: wire.file_exists, file_availability: availability }
		: null;
}

/** A pending row's availability settled from its /rb-meta answer, or null
 * when there is nothing to settle (row already settled, or no rb-meta yet).
 *
 * The listing's row-hydration budget leaves most of a cold collection
 * AVAILABILITY_PENDING and nothing re-asks; /rb-meta's file_exists is a
 * full stat (its type cannot say pending), so it is disk truth, not a guess.
 * A settled row keeps its typed status (awaiting_volume, streaming). */
export function settledAvailabilityFromRbMeta(
	row: Pick<BrowserRow, 'file_exists' | 'file_availability'>,
	meta: { file_exists: boolean; is_streaming: boolean } | null
): Pick<BrowserRow, 'file_exists' | 'file_availability'> | null {
	if (meta === null || row.file_availability !== 'AVAILABILITY_PENDING') return null;
	if (meta.is_streaming) return { file_exists: false, file_availability: 'streaming' };
	else if (meta.file_exists) return { file_exists: true, file_availability: 'present' };
	else return { file_exists: false, file_availability: 'absent' };
}

/** Merge rb-meta disk truth onto a pending row and name a streaming URI.
 * Returns the input row when nothing settles. */
export function applySettledAvailability<
	T extends {
		file_exists: boolean | null;
		file_availability?: BrowserRow['file_availability'] | null;
		file_path?: string | null;
		rb_meta?: { file_exists: boolean; is_streaming: boolean; folder_path?: string | null } | null;
	}
>(row: T): T {
	const settled = settledAvailabilityFromRbMeta(
		{
			file_exists: row.file_exists,
			file_availability: row.file_availability ?? 'AVAILABILITY_PENDING'
		},
		row.rb_meta ?? null
	);
	if (settled === null) return row;
	const path = row.file_path ?? row.rb_meta?.folder_path ?? null;
	return {
		...row,
		...settled,
		file_availability: nameStreamingAvailability(settled.file_availability, path, null)
	};
}

// too_short / no_pulse: bpm was analyzed and no tempo was measured (issue
// #5986). Only the bpm lane carries them; each lane keeps its own narrower type
// through listingLaneStatus's type parameter.
type LaneStatus = 'ok' | 'failed' | 'missing' | 'available-not-selected' | 'too_short' | 'no_pulse';

const STOCK_MISSING_REASON = {
	key: 'key not analyzed',
	bpm: 'bpm not analyzed',
	loudness: 'loudness_lufs not analyzed'
} as const;

type Lane = keyof typeof STOCK_MISSING_REASON;

/** Same predicate as `_lane_has_value` in the server's models.py: the server
 * omits "ok" exactly where this returns true, so the two must agree. */
function laneHasValue(value: unknown): boolean {
	return value !== null && value !== undefined && value !== '';
}

/** Status for a listing lane. The listing leaves an "ok" status off the wire
 * only beside the value that proves it, so an absent status is "ok" only when
 * `value` is present. An absent status with no value (an older or drifted
 * payload, or loudness, which has no value on this wire) is reported as
 * failed with a reason, never as a silent ordinary blank. */
export function listingLaneStatus<S extends LaneStatus>(
	status: S | undefined,
	value: unknown
): S | 'ok' | 'failed' {
	if (status !== undefined) return status;
	else if (laneHasValue(value)) return 'ok';
	else return 'failed';
}

/** Reason for a listing lane. A stock missing sentence is left off the wire. */
export function listingLaneReason(
	status: LaneStatus | undefined,
	reason: string | null | undefined,
	lane: Lane,
	value: unknown
): string | null {
	if (typeof reason === 'string' && reason.length > 0) return reason;
	if (status === 'missing') return STOCK_MISSING_REASON[lane];
	else if (status === undefined && !laneHasValue(value)) {
		return `server sent no ${lane} status for an empty value`;
	}
	return null;
}

export function rowFromPlaylistWire(wire: PlaylistTrackRowWire, order: number): BrowserRow {
	const availability = wireAvailability(wire);
	if (
		typeof wire.stable_id !== 'string' ||
		availability === null ||
		typeof wire.has_rb_mapping !== 'boolean'
	) {
		throw new Error(`hydrated playlist row ${order} malformed - backend contract point 4 not met`);
	}
	return {
		stable_id: wire.stable_id,
		item_id: wire.item_id ?? null,
		edit_id: wire.edit_id ?? null,
		in_ms: wire.in_ms ?? null,
		out_ms: wire.out_ms ?? null,
		fx: wire.fx ?? null,
		edit_label: wire.edit_label ?? null,
		created_by: wire.created_by ?? null,
		is_edit: wire.is_edit === true,
		valid: wire.valid !== false,
		order,
		title: wire.title,
		artist: wire.artist,
		album: wire.album ?? null,
		date_added: wire.date_added ?? null,
		year: wire.year ?? null,
		label: wire.label ?? null,
		last_played_at: wire.last_played_at ?? null,
		sources: wire.sources ?? [],
		key: wire.key,
		bpm: wire.bpm,
		rating: normalizeRating(wire.rating),
		color_id: wire.color_id ?? null,
		tags: wire.tags ?? [],
		etag: wire.etag,
		comments: wire.comments,
		tracklist_hidden: wire.tracklist_hidden === true,
		duration_ms: wire.duration_ms,
		genre: wire.genre,
		genre_reason: wire.genre_reason ?? null,
		genre_source: wire.genre_source ?? null,
		genre_guess: wire.genre_guess ?? null,
		energy: wire.energy,
		energy_source: wire.energy_source,
		energy_reason: wire.energy_reason,
		key_status: listingLaneStatus(wire.key_status, wire.key),
		key_reason: listingLaneReason(wire.key_status, wire.key_reason, 'key', wire.key),
		key_guess: wire.key_guess ?? null,
		key_guess_confidence: wire.key_guess_confidence ?? null,
		key_source: wire.key_source ?? null,
		bpm_status: listingLaneStatus(wire.bpm_status, wire.bpm),
		bpm_reason: listingLaneReason(wire.bpm_status, wire.bpm_reason, 'bpm', wire.bpm),
		bpm_source: wire.bpm_source ?? null,
		bpm_method: wire.bpm_method ?? null,
		bpm_confidence: wire.bpm_confidence ?? null,
		bpm_confidence_error: wire.bpm_confidence_error ?? null,
		bpm_disputed: wire.bpm_disputed ?? false,
		bpm_alternatives: wire.bpm_alternatives ?? [],
		bpm_pick: wire.bpm_pick ?? null,
		loudness_status: listingLaneStatus(wire.loudness_status, null),
		loudness_reason: listingLaneReason(
			wire.loudness_status,
			wire.loudness_reason,
			'loudness',
			null
		),
		...availability,
		file_availability: nameStreamingAvailability(
			availability.file_availability,
			typeof wire.file_path === 'string' ? wire.file_path : null,
			wire.streaming_provider
		),
		file_path: typeof wire.file_path === 'string' ? wire.file_path : null,
		is_streaming: wire.is_streaming,
		is_remote: wire.is_remote === true,
		has_remote_copy: wire.has_remote_copy === true,
		remote_stem_status: parseRemoteStemStatus(wire.remote_stem_status),
		deck_load_refusal: wire.deck_load_refusal ?? null,
		cloud_transfer: wire.cloud_transfer ?? null,
		offload: wire.offload ?? null,
		spotify_pending: wire.spotify_pending === true || wire.stable_id.startsWith('spotify-pending:'),
		streaming_provider: wire.streaming_provider ?? null,
		quality: wire.quality ?? null,
		play_count: typeof wire.play_count === 'number' ? wire.play_count : 0,
		plays: playFactsFromUnknown(wire),
		strip: decodePreviewStrip(wire.preview_b64, wire.preview_max),
		vocals: parseVocals(wire.vocals),
		stems: parseStemSummary(wire.stems),
		has_rb_mapping: wire.has_rb_mapping,
		artwork_available: wire.artwork_available,
		artwork_status: wire.artwork_status,
		rb_meta: null,
		revealed: false,
		match_context: null,
		lyrics: wire.lyrics ?? null,
		grid_quality: wire.grid_quality ?? null,
		...(typeof wire.has_beatgrid === 'boolean' ? { has_beatgrid: wire.has_beatgrid } : {}),
		tempo_curve: wire.tempo_curve ?? null,
		is_remix: wire.is_remix ?? null,
		is_radio_edit: wire.is_radio_edit ?? null
	};
}

/**
 * The listing's own streaming verdict (issue #3934). `TrackListItemOut`
 * once carried no `is_streaming` field (CHROME-02 added it on the Preview
 * branch; this verdict still wins when it says streaming), so All Tracks rows used to start at null
 * and learn they were streaming only once rb-meta hydrated, i.e. after the
 * operator had already tried to load or drag them; until then a streaming row
 * read as an ordinary broken link. The server already classifies a streaming
 * URI as `file_availability: 'streaming'`, so that status settles the flag up
 * front. Any other status stays null ("not known to be streaming"), which
 * keeps the lazy rb-meta fallback for the rest unchanged.
 */
export { nameStreamingAvailability } from './streaming-availability';

export function listRowIsStreaming(
	availability: FileAvailabilityStatus | null | undefined
): true | null {
	if (availability === 'streaming' || isNamedStreamingStatus(availability)) return true;
	return null;
}

export function rowFromListWire(track: TrackListItemWire, order: number): BrowserRow {
	const availability = wireAvailability(track);
	if (typeof track.stable_id !== 'string' || availability === null) {
		throw new Error(`tracks endpoint returned a non-track payload at row ${order}`);
	}
	return {
		stable_id: track.stable_id,
		item_id: null,
		edit_id: track.edit_id ?? null,
		in_ms: track.in_ms ?? null,
		out_ms: track.out_ms ?? null,
		fx: track.fx ?? null,
		edit_label: track.edit_label ?? null,
		created_by: track.created_by ?? null,
		is_edit: track.is_edit === true,
		valid: track.valid !== false,
		order,
		// TrackOut spells its nullable fields optional; a BrowserRow wants one
		// spelling of "unknown", so absent collapses onto null here.
		title: track.title ?? null,
		artist: track.artist ?? null,
		album: track.album ?? null,
		date_added: track.date_added ?? null,
		year: track.year ?? null,
		label: track.label ?? null,
		last_played_at: track.last_played_at ?? null,
		sources: track.sources ?? [],
		key: track.key ?? null,
		bpm: track.bpm ?? null,
		rating: normalizeRating(track.rating ?? null),
		color_id: track.color_id ?? null,
		tags: track.tags ?? [],
		// List items carry no ETag; rating edits lazily fetch one.
		etag: '',
		comments: track.notes ?? null,
		tracklist_hidden: track.tracklist_hidden === true,
		duration_ms: track.duration_ms ?? null,
		genre: track.genre ?? null,
		genre_reason: track.genre_reason ?? null,
		genre_source: track.genre_source ?? null,
		genre_guess: track.genre_guess ?? null,
		energy: track.energy,
		energy_source: track.energy_source,
		energy_reason: track.energy_reason,
		// STANDALONE-03: copy lane status/reason. Defaulting an absent status
		// to "ok" hid empty All Tracks cells with no reason, so an absent
		// status reads as "ok" only beside a served value (listingLaneStatus).
		key_status: listingLaneStatus(track.key_status, track.key),
		key_reason: listingLaneReason(track.key_status, track.key_reason, 'key', track.key),
		key_guess: track.key_guess ?? null,
		key_guess_confidence: track.key_guess_confidence ?? null,
		key_source: track.key_source ?? null,
		bpm_status: listingLaneStatus(track.bpm_status, track.bpm),
		bpm_reason: listingLaneReason(track.bpm_status, track.bpm_reason, 'bpm', track.bpm),
		bpm_source: track.bpm_source ?? null,
		bpm_method: track.bpm_method ?? null,
		bpm_confidence: track.bpm_confidence ?? null,
		bpm_confidence_error: track.bpm_confidence_error ?? null,
		bpm_disputed: track.bpm_disputed ?? false,
		bpm_alternatives: track.bpm_alternatives ?? [],
		bpm_pick: track.bpm_pick ?? null,
		loudness_status: listingLaneStatus(track.loudness_status, null),
		loudness_reason: listingLaneReason(
			track.loudness_status,
			track.loudness_reason,
			'loudness',
			null
		),
		...availability,
		file_path: typeof track.file_path === 'string' ? track.file_path : null,
		file_availability: nameStreamingAvailability(
			availability.file_availability,
			typeof track.file_path === 'string' ? track.file_path : null,
			track.streaming_provider
		),
		// CHROME-02 wire flag, with the listing's own availability verdict
		// (issue #3934) winning when it already says streaming.
		is_streaming:
			listRowIsStreaming(
				nameStreamingAvailability(
					availability.file_availability,
					typeof track.file_path === 'string' ? track.file_path : null,
					track.streaming_provider
				)
			) ??
			track.is_streaming ??
			null,
		streaming_provider: track.streaming_provider ?? null,
		is_remote: track.is_remote === true,
		has_remote_copy: track.has_remote_copy === true,
		remote_stem_status: parseRemoteStemStatus(track.remote_stem_status),
		cloud_transfer: track.cloud_transfer ?? null,
		offload: track.offload ?? null,
		deck_load_refusal: track.deck_load_refusal ?? null,
		spotify_pending: track.stable_id.startsWith('spotify-pending:'),
		quality: track.quality ?? null,
		play_count: typeof track.play_count === 'number' ? track.play_count : 0,
		plays: playFactsFromUnknown(track),
		strip: decodePreviewStrip(track.preview_b64, track.preview_max),
		vocals: parseVocals(track.vocals),
		stems: parseStemSummary(track.stems),
		has_rb_mapping: track.has_rb_mapping,
		artwork_available: track.artwork_available,
		artwork_status: track.artwork_status,
		rb_meta: null,
		revealed: false,
		match_context: null,
		lyrics: track.lyrics ?? null,
		grid_quality: track.grid_quality ?? null,
		is_remix: track.is_remix ?? null,
		is_radio_edit: track.is_radio_edit ?? null,
		enrichment: decodeEnrichment(track.enrichment)
	};
}

const isStringArray = (value: unknown): value is string[] =>
	Array.isArray(value) && value.every((item) => typeof item === 'string');

/**
 * Issue #15394: the listing's title-fix enrichment, flattened for the row.
 * Absent or null means no live proposal (undefined); any other shape is a
 * broken backend contract and throws rather than guessing a state.
 */
export function decodeEnrichment(value: unknown): BrowserRowEnrichment | undefined {
	if (value === null || value === undefined) return undefined;
	const wire = value as { state?: unknown; fields?: Record<string, unknown> | null };
	const fields = wire.fields;
	if (
		(wire.state !== 'proposed' && wire.state !== 'approved') ||
		typeof fields !== 'object' ||
		fields === null ||
		typeof fields.proposed_title !== 'string' ||
		typeof fields.proposed_artist !== 'string' ||
		!isStringArray(fields.tags)
	) {
		throw new Error(`listing row enrichment malformed: ${JSON.stringify(value)}`);
	}
	return {
		state: wire.state,
		proposed_title: fields.proposed_title,
		proposed_artist: fields.proposed_artist,
		tags: fields.tags
	};
}

/** Issue #15394: the row after its proposal was approved (applied) or rejected. */
export function rowAfterProposalDecision(
	row: BrowserRow,
	decision: 'apply' | 'reject'
): BrowserRow {
	if (decision === 'reject') return { ...row, enrichment: undefined };
	else if (row.enrichment === undefined) {
		throw new Error(`row ${row.stable_id} has no enrichment to approve`);
	}
	return { ...row, enrichment: { ...row.enrichment, state: 'approved' } };
}

/** What a library index row says before `POST /library/row-assets` answers for
 * it (LIBM-172): no strip yet, no vocal regions yet, cover not yet checked. No
 * sort, filter or search reads these fields (library-index-lazy-assets test).
 * Stems are not here: the row carries null ("stems not loaded for this row"). */
const INDEX_ROW_DEFERRED = {
	preview_b64: null,
	preview_max: null,
	vocals: { status: 'not_analyzed' },
	artwork_available: null,
	artwork_status: 'unresolved'
} as const satisfies Pick<
	TrackListItemWire,
	'preview_b64' | 'preview_max' | 'vocals' | 'artwork_available' | 'artwork_status'
>;

/** The index row's left-out fields that rowFromListWire requires but never copies. */
const INDEX_ROW_UNREAD: Pick<
	TrackListItemWire,
	| 'provenance'
	| 'tags'
	| 'created_at'
	| 'updated_at'
	| 'lyrics_available'
	| 'auto_cues_available'
	| 'stems_available'
	| 'stems'
> = {
	provenance: {},
	tags: [],
	created_at: '',
	updated_at: '',
	lyrics_available: false,
	auto_cues_available: false,
	stems_available: false,
	stems: { status: 'none' }
};

/** A library index row, or a full listing row (the boot first page), as a BrowserRow. */
export function rowFromIndexWire(
	item: TrackIndexItemWire | TrackListItemWire,
	order: number
): BrowserRow {
	if ('artwork_status' in item) return rowFromListWire(item, order);
	const row = rowFromListWire({ ...item, ...INDEX_ROW_DEFERRED, ...INDEX_ROW_UNREAD }, order);
	row.stems = null;
	return row;
}

/**
 * #14915 (the maintainer, Fri 13 Nov 2026: waveforms "so they appear when app opens"):
 * the boot first page is a full listing, strips and cover verdicts included,
 * while the index that replaces it seconds later carries none. A fresh index
 * row keeps the row assets its painted row already holds, so the first
 * screen's strips stay drawn instead of blanking and being asked for again.
 * Only a painted row with a strip carries: one without stays strip-less, and
 * the strip filler asks for it as before.
 */
export function carryRowAssets(fresh: BrowserRow, painted: BrowserRow | undefined): BrowserRow {
	if (painted === undefined || fresh.strip !== null || painted.strip === null) return fresh;
	return {
		...fresh,
		strip: painted.strip,
		vocals: painted.vocals,
		stems: painted.stems,
		artwork_available: painted.artwork_available,
		artwork_status: painted.artwork_status,
		tempo_curve: painted.tempo_curve ?? null
	};
}

/** Each fresh row with the row assets of the painted row for the same track (#14915). */
export function carryPaintedRowAssets(
	fresh: readonly BrowserRow[],
	painted: readonly BrowserRow[]
): BrowserRow[] {
	const byId = new Map(painted.map((row) => [row.stable_id, row]));
	return fresh.map((row) => carryRowAssets(row, byId.get(row.stable_id)));
}
