/**
 * GET /api/v1/tracks/{stable_id}/anlz wire payload, mirrored 1:1
 * (COMPONENT-MAP 2.3). Empty arrays are REAL states (track has no cues / no
 * beatgrid) - never pad.
 *
 * Split out of the former lib/rb/types.ts god module: this module owns the
 * analysis contract only. Nothing here is a client read model.
 */

import type { BpmAlternative } from '$lib/rb/bpm-dispute';
import type { HotCueSlot } from './hot-cue-types';

/** Cue taxonomy from the /anlz endpoint. Kind 9-11 rows are excluded server-side v1. */
/** `transition_in` (AGENT-51): the user's transition-in cue, one per track, no slot. */
export type AnlzCueKind = 'memory' | 'hot_cue' | 'loop' | 'transition_in';

/** One waveform band set. Arrays are same-length normalised floats 0..1. */
export interface AnlzWaveformBands {
	/** Number of points in each band array. */
	length: number;
	/** Low-frequency energy per point (rendered orange). */
	low: number[];
	/** Mid-frequency energy per point (rendered blue). */
	mid: number[];
	/** High-frequency energy per point (rendered white). */
	high: number[];
}

/** Waveform payload: 400-point preview strip + <=38400-point detail. */
export interface AnlzWaveform {
	/** 'tri' = real tri-band colour data (.EXT PWV5/PWV4); 'mono' = heights only
	 * (PWAV/PWV3) - when 'mono' the client renders a single-colour waveform,
	 * NEVER synthesised bands. */
	kind: 'tri' | 'mono';
	/** Native 400-point PWAV overview (deck strip + browser Preview column). */
	preview: AnlzWaveformBands;
	/** PWV3/PWV5 downsampled server-side via per-bucket max (wavestack rows). */
	detail: AnlzWaveformBands;
}

/** One beat from ANLZ PQTZ. */
export interface AnlzBeat {
	/** Beat number within the bar, 1..4. n == 1 is the bar tick. */
	n: number;
	/** Local BPM at this beat. */
	bpm: number;
	/** Beat time in SECONDS from track start. */
	t: number;
	/** Present on /beatgrid-fallback beats. true = synthesized past the last
	 * detected downbeat. Omitted on rekordbox PQTZ. */
	extrapolated?: boolean;
	/** Set on every beat when the grid's bar phase is below the floor. */
	bar_phase_untrusted?: boolean;
}

/** Which producer this beatgrid block came from. REQUIRED on every payload.
 *
 * The wire discriminator `hasTrustedBeatGrid` keys off. It is stated by BOTH
 * branches of the server's `build_anlz_payload`, never inferred from which
 * other fields happen to be present: a required field going missing or being
 * renamed must not be able to relabel an own payload as rekordbox and hand it
 * quantize, Beat Sync and beat loops by default. Consumers treat any value
 * other than these two as its own explicit untrusted branch. */
export type AnlzBeatgridSource = 'own' | 'rekordbox';

/** Lane status for an OWN beatgrid block (NATIVE-01). `missing` means no own
 * record has been written for this track yet (the backfill queue is the fix);
 * `failed` means the analyzer ran and could not measure, and carries the
 * lane's named reason. `ok` with an empty `beats` array is a contract
 * violation, not a state: the server refuses to serve one. */
export type AnlzBeatgridStatus = 'ok' | 'failed' | 'missing';

/** Beatgrid payload: ANLZ PQTZ when `source` is 'rekordbox', the own analysis
 * record when it is 'own'. */
export interface AnlzBeatgrid {
	/** Which producer served this block. Required; see AnlzBeatgridSource. */
	source: AnlzBeatgridSource;
	/** Total beats; always equal to beats.length. 0 with empty beats[] is a
	 * real no-grid state on a rekordbox payload. */
	beat_count: number;
	/** Ordered beats. */
	beats: AnlzBeat[];
	/** Own payloads only. A rekordbox-sourced block never carries it. */
	status?: AnlzBeatgridStatus;
	/** Own payloads only; the lane's named failure reason, null when ok. */
	reason?: string | null;
	/** Own payloads with `status: ok` only: the published ordinary-unit BPM
	 * this grid's beats project from, so the deck's public BPM cannot disagree
	 * with the grid it plays against. */
	bpm?: number;
	/** Own payloads: the fit's confidence (0..1), the GRID-OCTAVE-02 hover line's "(confidence 0.0)". */
	bpm_confidence?: number | null;
	/** Own payloads with `status: ok` only. One-anchor grids set `false`.
	 * Multi-anchor maps omit this field (the beats already carry local bpm;
	 * the grid is trusted). Rekordbox omits it. `true` means a static grid
	 * the analyzer distrusts (legacy / defensive). */
	static_grid_untrusted?: boolean;
	/** Own payloads only. True when the bar-phase vote is below the floor.
	 * The tempo line is still the grid. Beat numbers are not a trusted downbeat. */
	bar_phase_untrusted?: boolean;
	/** GRIDEDIT-6235b: the user's grid adjust / grid shift already applied to
	 * `beats` above (apps/shared/state/grid_edit.py). Absent = no edit. */
	edit?: AnlzBeatgridEdit;
	/** Set only by beatgrid-fallback.ts: this grid came from /beatgrid-fallback,
	 * which never applies a stored grid edit, so the deck refuses to edit it.
	 * On the grid itself so it is replaced with the grid (Sentry on PR #8132). */
	fallback?: true;
	/** Set only by beatgrid-fallback.ts: the /beatgrid-fallback `backend` that
	 * produced this grid (e.g. 'librosa'), so the deck can say whose grid it is. */
	fallback_backend?: string;
	/** GRIDEDIT-9763: set only while the user has locked this track's grid; the
	 * server then refuses grid edits with 409 GRID_LOCKED. Absent = unlocked. */
	locked?: true;
}

/** One grid source's stored edit, as `/anlz` and `/grid-edit` report it. */
export interface AnlzBeatgridEdit {
	/** The grid the edit belongs to; always the block's own `source`. */
	source: AnlzBeatgridSource;
	/** Every beat moved by this many ms, later when positive. */
	offset_ms: number;
	/** Bar 1 moved by this many whole beats, later when positive (-1..2). */
	beat_shift: number;
	/** Tempo anchors placed by hand, sorted by time (GRIDEDIT-10220); absent when none. */
	anchors?: AnlzGridAnchor[];
}

/** One hand-placed tempo change: from the grid line nearest `at_s` on, `bpm`. */
export interface AnlzGridAnchor {
	/** Served time in SECONDS (after the grid adjust). */
	at_s: number;
	bpm: number;
}

/** One warp-map anchor persisted per track (issue #11199, parent #425). */
export type AnlzWarpAnchorKind = 'analyzed' | 'locked' | 'creative';

export interface AnlzWarpAnchor {
	/** Source audio time in SECONDS from track start. */
	source_s: number;
	/** Musical beat coordinate (0 = first beat). */
	beat: number;
	kind: AnlzWarpAnchorKind;
}

/** Saved warp map beside analysis; does not modify source audio. */
export interface AnlzWarpMap {
	v: 1;
	anchors: AnlzWarpAnchor[];
	/** Canonical document SHA-256 when stored with a checksum. */
	checksum?: string;
}

/** One tempo change detected by the own beatgrid analyzer (NATIVE-03). */
export interface AnlzTempoChange {
	/** Time of the change in SECONDS from track start. */
	at_s: number;
	/** Mean BPM of the section before the change, in the published octave. */
	bpm_before: number;
	/** Mean BPM of the section after it, in the published octave. */
	bpm_after: number;
	/** Rank score for the changepoint, 0..1. Not a probability. */
	confidence: number;
}

/** One cue/loop row sourced from djmdCue (ANLZ PCOB is empty in rb6/7). */
export interface AnlzCue {
	/** memory | hot_cue | loop (djmdCue Kind 0 / 1..8 / OutMsec > 0). */
	kind: AnlzCueKind;
	/** Hot-cue bank letter A..H; null for memory cues. */
	slot: HotCueSlot | null;
	/** Cue-in position in MILLISECONDS. */
	in_ms: number;
	/** Loop-out position in ms; null when not a loop. */
	out_ms: number | null;
	/** True when this row defines a loop (out_ms present). */
	is_loop: boolean;
	/** True when rekordbox stored this loop as the active one. */
	active_loop: boolean;
	/** Vendor loop-size metadata. Values originating in djmdCue can be packed;
	 * do not display this as a beat count without validating its encoding. */
	beat_loop_size: number | null;
	/** rekordbox colour table index for the marker; null when unset. */
	color_table_index: number | null;
	/** User comment on the cue ('2nd drop'); null when unset. */
	comment: string | null;
}

/** A save/clear reversal token: single-use, redeemable to undo one hot-cue
 * mutation. Lives here (not hot-cue-types.ts) because it is typed against
 * AnlzCue and hot-cue-types.ts is upstream of this module. */
export interface HotCueReversal {
	reversal_id: string;
}

/** Result of a hot-cue save/rename/clear: the resulting cue (or null when
 * cleared), the slot's fresh revision, and a reversal when the change can be
 * undone. */
export interface HotCueMutation {
	cue: AnlzCue | null;
	revision: string;
	reversal?: HotCueReversal;
}

/** One hot-cue bank slot as read back from GET /hot-cues. */
export interface HotCueSlotState {
	slot: HotCueSlot;
	cue: AnlzCue | null;
	revision: string;
}

/** One phrase from ANLZ .EXT PSSI; response field may be an empty array. */
export interface AnlzPhrase {
	/** Phrase start in seconds. */
	start_s: number;
	/** Phrase end in seconds. */
	end_s: number;
	/** Raw PSSI phrase kind id (rendered as chevron cadence only at v1). */
	kind: number;
	/** Raw PSSI mood id. */
	mood: number;
	/** Own sections only (`source: 'own'`, kind and mood 0): the model's section label. */
	label?: string;
	/** Present only on own sections; PSSI phrases carry no per-phrase source. */
	source?: 'own' | 'own-fast';
	/** Own sections only, when the producer reports it: an ambient intro or
	 * outro (no beat), painted lighter and hatched by the section overlay. */
	ambient?: boolean;
	/** Own sections only (STRUCT-07): a drop span right after another drop span,
	 * the same drop cut in two, so it has no drop moment of its own. */
	continuation?: boolean;
	/** Own sections only, when present: the model's raw label before it was
	 * mapped onto DJ vocabulary. Informational; `label` is what renders. */
	model_label?: string;
}

/** Which producer filled `phrases`: on the rbx Phrase lane rekordbox PSSI wins when
 * present (STRUCT-02); on the own lane only own sections are served (STRUCT-04). */
/** A drop, break or build moment from `apps/analysis_structure/drop_events.py`. */
export interface AnlzPhraseMoment {
	kind: 'drop' | 'break' | 'build';
	time_s: number;
	bar: number | null;
	/** Drops only: 1, 2, ... for real drops; null for a fake drop. */
	number?: number | null;
	/** Drops only: under 4 bars and followed by a withdrawn section. */
	fake?: boolean;
}

export type AnlzPhrasesSource = 'rekordbox' | 'own' | 'own-fast' | 'none';

/** One vocal region from rekordbox PVDI or demucs vocal-cache. */
export interface AnlzVocalRegion {
	start_s: number;
	end_s: number;
	intensity?: number;
}

/** Vocals lane on GET /tracks/{stable_id}/anlz (same shape as listing rows). */
export interface AnlzVocals {
	status: 'rekordbox' | 'no_vocals' | 'demucs' | 'not_analyzed';
	fps?: number;
	regions?: AnlzVocalRegion[];
}

/** Optional analyzer hints for future dynamic key and tempo-aware sync. */
export interface AnlzPerformanceHints {
	/** Key changes detected across the track; absent until a real analyzer emits them. */
	dynamic_key?: boolean;
	/** Set `true` on an own payload whose tempo map has more than one anchor
	 * (`tempo_changes` non-empty). Absent when static or not analyzed. */
	dynamic_tempo?: boolean;
	/** Detected musical mode, e.g. major or minor; absent until truly analyzed. */
	musical_mode?: 'major' | 'minor';
	/** Named harmonic progression, e.g. I-V-vi-IV; absent until truly analyzed. */
	chord_progression?: string;
}

export type AnlzKeySegmentStatus = 'ok' | 'failed' | 'missing';

/** One key-change segment boundary on the own `/anlz` payload (NATIVE-05). */
export interface AnlzKeySegment {
	start_bar: number;
	end_bar: number;
	start_s: number;
	end_s: number;
	key_camelot: string;
	key_openkey: string;
	confidence: number;
}

/** Own key lane segments block on `/anlz`. */
export interface AnlzKeySegments {
	status: AnlzKeySegmentStatus;
	reason: string | null;
	segments: AnlzKeySegment[];
}

/** Our own ffmpeg-decoded waveform status for a track with NO rekordbox
 * mapping (issue #735). Present ONLY on that branch - a rekordbox-mapped
 * track's response has no ``local_waveform`` key at all. */
export interface AnlzLocalWaveform {
	/** 'decoded' once our ffmpeg path produced peaks; 'not_decoded' names why
	 * in `reason` (no ffmpeg, no audio, saturated decoder, etc) - never a
	 * synthesised shape. */
	status: 'decoded' | 'not_decoded';
	reason: string | null;
	/** 120x3-band browser strip, same 360-byte contract as a listing row's
	 * preview_b64 - present only once status is 'decoded'. */
	preview_b64: string | null;
	preview_max: number | null;
	/** True only on a 'not_decoded' caused by a TRANSIENT condition (decoder
	 * momentarily saturated) - the caller should retry, and the response is
	 * sent with `Cache-Control: no-store` so it never sticks. Absent/false
	 * means a fact about the track itself (no ffmpeg, corrupt audio, missing
	 * file); retrying will not help. */
	retryable?: boolean;
}

/** Full GET /tracks/{stable_id}/anlz response. */
export interface AnlzData {
	/** 40-hex stable id the payload belongs to. */
	stable_id: string;
	/** The points param the detail waveform was downsampled to (<=38400). */
	points: number;
	/** Waveform bands; see AnlzWaveform. */
	waveform: AnlzWaveform;
	/** Beatgrid; see AnlzBeatgrid. */
	beatgrid: AnlzBeatgrid;
	/** Cues + loops; sparse coverage is real - most tracks show none. */
	cues: AnlzCue[];
	/** Phrases: rekordbox PSSI, else own sections, else an empty array. */
	phrases: AnlzPhrase[];
	/** Which producer filled `phrases`; `none` means nothing was measured. */
	phrases_source?: AnlzPhrasesSource;
	/** Vocal coverage for mix-window ranking; absent when never analyzed. */
	vocals?: AnlzVocals;
	/** Own sections only (STRUCT-07): drop, break and build MOMENTS (section starts on
	 * the track's own downbeats), in time order. Absent or empty when the sections
	 * have no DJ labels. */
	phrase_moments?: AnlzPhraseMoment[];
	/** Own-section sidecar status whenever one exists, including a failed one. */
	own_phrases?: {
		status: 'ok' | 'failed' | 'pending';
		reason: string | null;
		producer: string | null;
		producer_version: string | null;
	};
	/** Own beatgrid payloads only: time-stamped tempo-change markers, empty
	 * `[]` when static. A rekordbox-sourced payload has no such key at all. */
	tempo_changes?: AnlzTempoChange[];
	/** Own key lane only: bar-indexed key segments with their own status. */
	key_segments?: AnlzKeySegments;
	/** Optional, real analyzer-only detail. Absence means not analyzed. */
	performance_hints?: AnlzPerformanceHints;
	/** See AnlzLocalWaveform; absent for a rekordbox-mapped track. */
	local_waveform?: AnlzLocalWaveform;
	/** PARITY-02: which lane `beatgrid` above actually came from for this
	 * response. 'own' means the apps.analysis-derived grid (identical
	 * {n,bpm,t} shape) was swapped in per the current rbx-vs-own selection -
	 * see analysis-source.svelte.ts. */
	beatgrid_source: 'rekordbox' | 'own';
	/** Set only when beatgrid_source is 'own' and no own analysis exists for
	 * this track: `beatgrid` is then the real empty grid, never a silent
	 * fallback to the rekordbox one, and this names why. */
	beatgrid_own_unavailable_reason: string | null;
	/** WHY `beatgrid_source` is what it is for THIS track (rb_assets_beatgrid_source.py
	 * `beatgrid_source_for_track`). 'unmapped-default' is STANDALONE-06's
	 * per-track own for a track rekordbox never mapped, which legitimately
	 * differs from the lane-wide selection; 'selection' means the track
	 * follows that selection. The engine always sends it; it is optional only
	 * for payloads the client builds itself, and absence reads as the stricter
	 * 'selection' (see beatgrid-source-basis.ts). */
	beatgrid_source_basis?: AnlzBeatgridSourceBasis;
	/** GRID-MIK-01 / GRID-PHASE-01 (grid_phase_overlay.py): whose beats
	 * `beatgrid` actually carries. `beatgrid_source` keeps naming the lane
	 * (grid edits key on it); 'mik' is Mixed In Key's grid standing in for a
	 * missing or low-confidence own grid. */
	grid_source?: AnlzGridSource;
	/** Where the lines' phase came from: the fit, MIK's grid, or the kick. */
	grid_phase?: AnlzGridPhase;
	/** How far that phase source moved the lines, ms (+ = later). */
	grid_phase_shift_ms?: number;
	/** Why the grid is what it is, in words. */
	grid_source_reason?: string;
	/** GRID-OCTAVE-02: our tempo and Mixed In Key's disagree and no pick is
	 * stored; the deck readout shows the dispute marker. */
	bpm_disputed?: boolean;
	/** Both tempos, ours first, whenever they disagree. */
	bpm_alternatives?: BpmAlternative[];
}

/** See `AnlzData.grid_phase`. */
export type AnlzGridPhase = 'fitted' | 'mik' | 'kick';

/** See `AnlzData.grid_source`. */
export type AnlzGridSource = 'own' | 'own_disputed' | 'rekordbox' | 'mik' | 'none';

/** See `AnlzData.beatgrid_source_basis`. */
export type AnlzBeatgridSourceBasis = 'selection' | 'unmapped-default';
