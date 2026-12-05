/**
 * Pure canvas painters for the wavestack rows (build unit: wavestack,
 * COMPONENT-MAP 1.2 / SCREENSHOT-SPEC 2).
 *
 * The caller owns the canvas, DPR transform and the rAF policy; every
 * function here is a stateless painter working in CSS-pixel space.
 * Colours come from the .perf-root CSS vars (theme.css) via readPalette -
 * no duplicated hex values.
 *
 * Rendering honesty: tri-band rows draw the three REAL band arrays; 'mono'
 * payloads draw a single-colour waveform from the per-point max of whatever
 * band arrays the server filled - bands are NEVER synthesised.
 */
import { vocalsOf } from '$lib/rb/vocals';
import { shouldPaintBeatGrid } from '$lib/player/grid-features';
import type { AnlzBeat, AnlzData, AnlzTempoChange, AnlzWaveform } from '$lib/rb/anlz-types';
import type { LoopState } from '$lib/rb/deck-state-types';
import type { WaveHeight } from '$lib/rb/wave-height';
import type { WaveGridLines } from '$lib/rb/wave-grid-lines';
import type { WaveformDesign } from '$lib/rb/waveform-design';
import type { BandGains } from '$lib/rb/wave-eq-gains.svelte';
import {
	AMP_GAMMA,
	ampOf,
	bandHeightScale,
	bucketMax,
	HIGH_BAND_SCALE,
	MID_BAND_SCALE,
	mirrorRect,
	normsFor,
	upRect,
	type BandNorms
} from './wave-amp';
import {
	BAND_ORDER,
	bandHeightScaleFor,
	blitBandLayers,
	type BuiltHeight,
	cachedBandLayers,
	keepBuiltHeight,
	drawBandLayer,
	newBandCanvas,
	resetBandLayerCache,
	rgbColumnColor
} from './wave-band-layers';
import {
	beatLineStrideForWindow,
	LOOP_MIN_BAND_PX,
	loopBandPx,
	visibleBeatLines,
	type BeatLineGeometry,
	type LoopBandSource
} from './wave-math';
import { blockSnapApiFor, type BlockSnapApi } from './block-layout-lazy.svelte';
import {
	drawLoopCueBands,
	drawPhraseMarkers,
	drawPointCueMarkers,
	ALL_CUE_MARKERS_VISIBLE,
	MARKER_BAND_PX,
	type CueMarkerVisibility,
	type WavePalette
} from './cues';
import { sectionSpanAtTime, type SectionRecolorCtx, type SectionSpan } from './section-span';
import type { SectionPalette } from './section-palette';
import type { SectionsMainStyle } from '$lib/rb/section-overlay-prefs';
import { sectionsApiFor, type SectionsApi } from './sections-lazy.svelte';
import { drawPlanCurves } from './plan-curves-render';
import { drawTempoCurve, TEMPO_LANE_COLORS, type TempoCurveData, type TempoLaneColors, type TempoLaneScale } from './tempo-marks';
import type { PlanDeckOverlay } from '$lib/rb/plan-overlay';
import {
	drawGhostSeekPlayhead,
	drawMasterDownbeatOverlay,
	CLICK_TRACK_SHOW_ALL,
	drawMasterGridGhost,
	drawPlayheadWithColors,
	type ClickTrackShow,
	type MasterDownbeatOverlay
} from './wave-playhead-render';
import { drawSlipMarker, slipWindowX } from './slip-marker';

/** Beat Sync follower playhead colours, keyed by PlayheadTone. Declared here,
 * not in wave-playhead-render.ts: that module draws with whatever colour map
 * it is handed (drawPlayheadWithColors) precisely so it never imports back
 * from this file - a real frontend.import_cycles regression, not a style
 * preference. This is also why this module's own source text still carries
 * the literal tests/unit/stopped-deck-presentation.test.mjs reads for the
 * stopped-deck-is-white regression. */
export const PLAYHEAD_COLORS = {
	stopped: '#fff',
	now: '#e23a32',
	master: '#e0cc6e',
	bar1: '#35c04f',
	synced: '#7ed992',
	drift: '#ff2d2d'
} as const;

export type PlayheadTone = keyof typeof PLAYHEAD_COLORS | 'masterSynced';

export function drawPlayhead(
	ctx: CanvasRenderingContext2D,
	w: number,
	h: number,
	tone: PlayheadTone = 'now',
	timeMs: number = 0,
	playheadFrac: number = 0.5
): void {
	drawPlayheadWithColors(ctx, w, h, PLAYHEAD_COLORS, tone, timeMs, playheadFrac);
}

// Cue-marker painting, the wavestack palette and its WCAG contrast floor
// live in ./cues (issue #877) - readPalette/WavePalette re-exported here so
// WaveRow.svelte keeps its one import path; contrastRatio/CUE_MIN_CONTRAST/
// relativeLuminance have no caller outside ./cues itself, so they are not
// re-exported (wave-cue-contrast.test.mjs loads ./cues directly).
export { readPalette } from './cues';
export type { WavePalette } from './cues';

/** Vocal-region bar colour (SPIKE-B1 blue bars). A literal on purpose:
 * theme.css belongs to the shared theme unit and the canvas painters
 * already mirror colours as literals where a var cannot be read cheaply.
 * Shared by the wavestack rows, deck strip and browser preview strips. */
export const VOCAL_BLUE = '#4fb2ff';

/** Mid and high bands paint at this alpha over the opaque low band, so the
 * stacked tri-band reads through itself. Shared with the jog-wheel radial
 * painter (jog-radial-render.ts) so the two cannot drift apart. */
export const WAVE_UPPER_BAND_ALPHA = 0.9;

/** Height of the vocal bar layer in CSS px ('2px-ish' per requirement). */
export const VOCAL_BAR_PX = 2;

/** Engaged-loop band colour, as bare `r, g, b` so callers can pick an alpha.
 * Shared by every waveform surface so one loop reads the same on the
 * wavestack row and on the deck's overview strip (DECKUX-04). */
export const LOOP_ORANGE_RGB = '232, 161, 58';

/** Translucent body of the loop band; the waveform stays readable under it. */
export const LOOP_FILL_ALPHA = 0.42;

/** Near-solid in/out edges so the loop boundaries are unambiguous. */
export const LOOP_EDGE_ALPHA = 0.95;

/** Widest in/out edge in surface px. Narrow bands get proportionally
 * thinner edges (see drawLoopRegion) so a short loop stays a band, not
 * two overlapping edges. */
const LOOP_EDGE_MAX_PX = 3;

/** PVDI region intensity (1..4, max-in-run per SPIKE-B1) -> bar opacity,
 * ramp 0.5 -> 1.0 so stronger vocal passages read stronger. Real data
 * only: callers must never invoke this without a rekordbox-status region. */
export function vocalAlpha(intensity: number): number {
	const i = Math.max(1, Math.min(4, Math.round(intensity)));
	return 0.5 + ((i - 1) * 0.5) / 3;
}

/** Seconds of track visible across one row. Lives in wave-window.ts so a
 * component that needs only this constant does not import render.ts and the
 * backend module it reaches. Re-exported here for existing importers. */
export { WAVE_WINDOW_S } from './wave-window';
import { WAVE_WINDOW_S } from './wave-window';

/** 'blocks' design geometry: BLOCK_BAR_PX-wide bars on a BLOCK_PITCH_PX
 * pitch, i.e. a 1px gap. A full deck row paints them MIRRORED about the
 * centerline (the standard waveform, the maintainer Tue 6 Oct 2026); each half of a
 * split row and the small strips paint them ONE-SIDED, growing up from a
 * bottom baseline. Rendering style only, heights are the real data. */
export const BLOCK_BAR_PX = 2;
export const BLOCK_PITCH_PX = 3;
/** The gap stays fixed when change-snapping varies a block's pitch
 * (block-layout.ts): bar width = pitch - BLOCK_GAP_PX. */
export const BLOCK_GAP_PX = BLOCK_PITCH_PX - BLOCK_BAR_PX;

/** How a block's height is derived from its band data (skin preview).
 * Two curves, chosen by the waveform's ORIGIN (blocksCurveFor), never by its
 * data (the maintainer, Tue 6 Oct 2026, bug B5; CORE option (b) for v1):
 *  - 'true-peak' (rekordbox-analysed waveforms): band values over the
 *    track's TRUE per-band peak (bandPeaksFor), so no input exceeds full
 *    scale and nothing is clamped; default and no-grid variant 'max', the
 *    same v^AMP_GAMMA display curve the tri-band rows use. The old p99
 *    divisor pushed every block whose bucket max beat the per-point p99 past
 *    1.0, and the clamp painted those as solid full-height runs.
 *  - 'legacy-p99' (waveforms Open DJ decoded itself): the pre-B5 curve,
 *    unchanged: p99 divisor, inputs clamped at 1, 'blend', no-grid 'kick'.
 *    Their low band is clipped AT THE SOURCE (16-bit decode of a filter that
 *    overshoots full scale), so no display curve can fix it; this one hides
 *    it least badly until the decoder gains headroom.
 *  - max:      per-block max of all bands, gamma-lifted.
 *  - kick:     LOW band dominant, mid/high minor, gamma > 1 (expands peaks).
 *  - contrast: stretched between the rolling min/max over ~1 beat, scaled
 *              by that window's max so quiet sections stay quiet.
 *  - onset:    rise above the rolling mean over ~1/4 beat, plus a floor.
 *  - blend:    mix(max, contrast, BLEND_CONTRAST): a small step from max
 *              that still separates neighboring beats. */
export type BlocksVariant = 'max' | 'kick' | 'contrast' | 'onset' | 'blend';

/** Height curve for 'blocks'; see BlocksVariant. */
export type BlocksCurve = 'true-peak' | 'legacy-p99';

/** The waveform's origin as the /anlz contract states it: `local_waveform` is
 * present ONLY on a track Open DJ decoded itself and absent on a
 * rekordbox-mapped one (anlz-types.ts AnlzLocalWaveform). An explicit flag,
 * never inferred from the band data. */
export function blocksCurveFor(anlz: Pick<AnlzData, 'local_waveform'>): BlocksCurve {
	return anlz.local_waveform === undefined ? 'true-peak' : 'legacy-p99';
}

export const BLOCKS_CFG = {
	/** 'true-peak' default: 'max', no contrast expansion (B5). 'blend' and the
	 * rest stay for /mockups/blocks-variance and the legacy curve. */
	VARIANT_DEFAULT: 'max' as BlocksVariant,
	/** 'legacy-p99' default and no-grid variant: the pre-B5 values. */
	LEGACY_VARIANT_DEFAULT: 'blend' as BlocksVariant,
	LEGACY_NO_GRID_VARIANT: 'kick' as BlocksVariant,
	/** 0.25: whole-track neighbor variance 2.56x max on Strobe (contrast alone was 12x). */
	BLEND_CONTRAST: 0.25,
	KICK_LOW_WEIGHT: 0.8,
	KICK_GAMMA: 1.6,
	CONTRAST_WINDOW_BEATS: 1,
	ONSET_WINDOW_BEATS: 0.25,
	ONSET_FLOOR: 0.2,
	/** contrast/onset/blend need a beat period; with no beat grid they paint
	 * as 'max' (stated here, not hidden in the painter). */
	NO_GRID_VARIANT: 'max' as BlocksVariant,
	/** Snap block left edges to moderate-or-larger energy changes and to the
	 * painted beat grid (block-layout.ts), so averaging into fixed-pitch
	 * buckets never smears a hit's edge into the block before it. */
	SNAP_DEFAULT: true
} as const;

interface WaveBandImage extends BuiltHeight {
	/** Tiles of the whole-track image, built on first sight (WAVEZOOM-01). */
	tiles: Map<number, HTMLCanvasElement>;
	/** Width in px of the whole-track image the tiles cut up. */
	fullW: number;
	key: string;
	/** px per track-second the image was built at; draw scales from this. */
	pxPerS: number;
	/** Section spans baked under the bands (memoized per phrases array), or null. */
	sections: readonly SectionSpan[] | null;
	/** 'blocks' heights and shares for the whole width, computed once per
	 * image so every tile cuts the same bars (contrast and onset variants
	 * read neighbours across tile edges). */
	blocks: BlockColumns | null;
}

interface BlockColumns {
	heights: Float32Array;
	shares: { low: Float32Array; mid: Float32Array; high: Float32Array } | null;
	/** Snapped block edges (block-layout.ts); undefined = the fixed pitch. */
	edges: Int32Array | undefined;
}

/**
 * Band image reuse across tempo (PERF-GRID-02). The image is laid out in
 * TRACK time, so deck pitch only changes the horizontal scale it is drawn
 * at. The Beat Sync phase lock nudges a follower's pitch every few hundred
 * ms; keying the image on the live px-per-second rebuilt the whole-track
 * image on every nudge. Now an image is reused, scaled at draw, while the
 * live scale stays within PITCH_TOLERANCE of the scale it was built at. A
 * real tempo move (a fader throw, a new master) still rebuilds, so the
 * resampling never exceeds 3%. Row height is reused the same way, by a
 * vertically scaled blit (PERF-PAINT-10529). Width, design and palette still
 * select their own image.
 */
export const BAND_CACHE_CFG = {
	PITCH_TOLERANCE: 0.03,
	/** Tile width of the cached band image (WAVEZOOM-01). One canvas the
	 * width of the whole track grew past what Chromium will paint: at 4 bars
	 * on a 5-minute track it is about 45,000 px and the row drew as a flat
	 * band. Tiles also mean a new zoom or tempo builds only the visible
	 * span. A multiple of BLOCK_PITCH_PX so fixed-pitch 'blocks' bars never
	 * straddle a tile edge; a snapped bar that does (DECKUX-42) paints its
	 * part in each tile, at whole px, so the two halves meet edge to edge. */
	TILE_PX: 4095,
	/** PERF-PAINT-10529 (#10218): a row-height drag blits the cached tiles
	 * vertically scaled while the live height stays within this share of the
	 * built height; past it the row rebuilds at once. */
	HEIGHT_REUSE_RATIO: 0.5,
	/** PERF-PAINT-10529 (#10218): consecutive draws at one new height before the
	 * row rebuilds there, so a settled row is pixel-exact again. */
	HEIGHT_SETTLE_FRAMES: 12
} as const;

/**
 * Band geometry is the expensive part of a scrolling waveform. It changes only
 * with the immutable waveform data, zoom, row width or palette (height reuses by scaled blit), so
 * retain an offscreen full-track image and translate it under the fixed
 * playhead. The image is deliberately transparent: moving overlays remain on
 * the destination canvas and no cached background can obscure them.
 */
/** Test-only cache reset. The production cache is weakly owned by ANLZ data. */
export function resetWaveBandCacheForTest(): void {
	// WeakMap has no clear(), so replace it for deterministic isolated tests.
	_bandImages = new WeakMap<AnlzWaveform, WaveBandImage>();
	resetBandLayerCache();
}

let _bandImages = new WeakMap<AnlzWaveform, WaveBandImage>();

/** Per-band p99 norms (wave-amp.ts normsFor), shared with the band layers. */
export const bandNormsFor = normsFor;

/** Per-waveform true peak cache - computed once per anlz payload. */
const _peakCache = new WeakMap<AnlzWaveform, BandNorms>();

function _peak(values: readonly number[]): number {
	let peak = 0;
	for (const v of values) if (v > peak) peak = v;
	return peak > 0 ? peak : 1;
}

/** Per-band TRUE peak over the whole detail array: the 'blocks' divisor.
 * Dividing by it keeps every block <= 1 without a clamp, so the loudest
 * moment of THIS track reaches full height and nothing else is pushed there.
 * A silent band divides by 1 (it stays 0, never NaN). */
export function bandPeaksFor(waveform: AnlzWaveform): BandNorms {
	const cached = _peakCache.get(waveform);
	if (cached !== undefined) return cached;
	const bands = waveform.detail;
	const peaks: BandNorms = { low: _peak(bands.low), mid: _peak(bands.mid), high: _peak(bands.high) };
	_peakCache.set(waveform, peaks);
	return peaks;
}

/** One frame's inputs. anlz null = loaded track without (or awaiting)
 * analysis: background + playhead only, never an invented waveform. */
export interface WaveRowFrame {
	widthCss: number;
	heightCss: number;
	positionMs: number;
	durationMs: number;
	anlz: AnlzData | null;
	palette: WavePalette;
	/** Playback-rate ratio (1 = unity). Warps the visible window into
	 * wall-clock seconds so beat-synced decks share grid spacing away from
	 * the playhead, not only at the center. */
	pitch: number;
	/** Engaged loop region (orange highlight); null when no active loop. */
	loop: LoopState | null;
	/** Beat Sync follower playhead tone; default `now` (red). */
	playheadTone?: PlayheadTone;
	/** Wall time for drift pulse animation. */
	playheadTimeMs?: number;
	/** STRUCT-05 `show_sections`: labeled section bands behind grid and cues. */
	showSections?: boolean;
	/** STRUCTUI-16331: main waveform section paint style; default `m1_tint`. */
	sectionsMainStyle?: SectionsMainStyle;
	/** Paint the section NAMES with the bands; default true. The flipped
	 * bottom half of a split row passes false (its text would read upside
	 * down), keeping the band tints only. */
	sectionLabels?: boolean;
	/** STRUCTUI `sections_sticky_title` (#15369): the playhead's section pinned as a chip; default false. */
	sectionsStickyTitle?: boolean;
	/** STRUCTUI `sections_next_countdown` (#15369): "DROP in N bars" beside the playhead; default false. */
	sectionsNextCountdown?: boolean;
	/** DECKUX-20: user-selected paint style; default tri-band. */
	waveformDesign?: WaveformDesign;
	/** WAVEQS-11733: 'full' (default) mirrored about the centre line; 'half' single-sided from the bottom baseline. */
	waveHeight?: WaveHeight;
	/** 'blocks' height model; default BLOCKS_CFG.VARIANT_DEFAULT. */
	blocksVariant?: BlocksVariant;
	/** 'blocks' geometry: true (default) = mirrored about the centerline,
	 * the standard full row; false = one-sided from the bottom baseline,
	 * which each half of a split row passes (split-row.ts). */
	blocksMirrored?: boolean;
	/** 'blocks' edges snapped to changes and beats; default BLOCKS_CFG.SNAP_DEFAULT. */
	blocksSnap?: boolean;
	/** DECKUX-21: master downbeat overlay while BeatSyncMax is on. */
	masterDownbeatOverlay?: MasterDownbeatOverlay | null;
	/** DECKUX-16564: the master click track (beats faint, phrase starts red) behind this row's
	 * waveform, the master row included. Same projection as the downbeat overlay. */
	masterBeatGhost?: MasterDownbeatOverlay | null;
	/** DECKUX-16564 `wave_click_beats` / `wave_click_phrases`; absent = both on. */
	clickTrackShow?: ClickTrackShow;
	/** Pending deferred seek ghost playhead (ms). */
	ghostSeekMs?: number | null;
	ghostSeekVisible?: boolean;
	/** DECKUX-16910: hidden SLIP head (ms, already clamped to the track); null or absent paints none. */
	slipMs?: number | null;
	/** WAVE-EQ-5230: the deck's live EQ/filter band gains as the engine reports
	 * them; null or absent draws the analysis unscaled. */
	bandGains?: BandGains | null;
	/** WAVEZOOM-6802: wall-clock seconds across the row. Required: legacy callers pass WAVE_WINDOW_S. */
	windowS: number;
	/** WAVEZOOM-6802c: playhead position across the row, 0..1. Required: legacy callers pass 0.5 (centered). */
	playheadFrac: number;
	/** WAVEZOOM-6802b: while a zoom step animates, the window the band cache is
	 * BUILT at (the wider of the two steps); every frame of the glide then
	 * scales that one cache instead of rebuilding tiles per frame. Unset, the
	 * cache is built at the drawn window. */
	cacheWindowS?: number;
	/** WAVEPLAN-7896: the pending plan's curves on this deck, in track time; absent or null draws nothing. A split row's
	 * bottom half is flipped as a whole afterwards (split-row.ts), which puts a knob's 1 at the row's outer edge. */
	planCurves?: PlanDeckOverlay | null;
	/** Issue #8339: the daemon's tempo-stability answer for the served grid,
	 * drawn as the tempo curve in place of the plain own-grid tempo_changes
	 * lines; absent or null keeps those lines. */
	tempo?: TempoCurveData | null;
	tempoColors?: TempoLaneColors;
	tempoScale?: TempoLaneScale;
	/** `show_tempo_lane` off: no tempo marks at all on this row. */
	hideTempo?: boolean;
	/** Issue #10248: which cue-marker kinds paint on this row; absent = all. A hidden 'loop' also hides the engaged-loop band. */
	cueMarkers?: CueMarkerVisibility;
	/** issue #10238 `show_vocal_lane` off: no vocal bars on this row. */
	hideVocals?: boolean;
	/** issue #10244 `wave_grid_lines`; default beats_bars. */
	gridLines?: WaveGridLines;
	/** Issue #10330 `wave_stem_follow`: paints in place of the mix bands (the soloed stem's
	 * envelope); the grid, loop, cues, phrases, labels, ghosts and playhead still paint over it. */
	body?: ((ctx: CanvasRenderingContext2D) => void) | null;
}

/** Paint one full row frame. ctx must already be DPR-scaled so all
 * coordinates here are CSS pixels. */
export function drawWaveRow(ctx: CanvasRenderingContext2D, frame: WaveRowFrame): void {
	const { widthCss: w, heightCss: h, palette } = frame;
	ctx.fillStyle = palette.bg;
	ctx.fillRect(0, 0, w, h);

	const pitch = frame.pitch;
	if (!Number.isFinite(pitch) || pitch <= 0) {
		throw new RangeError(`drawWaveRow: pitch must be finite and > 0, got ${pitch}`);
	}
	const durS = frame.durationMs / 1000;
	// The window is wall-clock; scale into track time via pitch so a
	// synced follower (pitch = masterBpm/nativeBpm) shows the same beat
	// spacing as the master across the whole row.
	const windowS = frame.windowS;
	if (!Number.isFinite(windowS) || windowS <= 0) {
		throw new RangeError(`drawWaveRow: windowS must be finite and > 0, got ${windowS}`);
	}
	const playheadFrac = frame.playheadFrac;
	if (!Number.isFinite(playheadFrac) || playheadFrac < 0 || playheadFrac > 1) {
		throw new RangeError(`drawWaveRow: playheadFrac must be within 0..1, got ${playheadFrac}`);
	}
	const trackWindowS = windowS * pitch;
	const tLeft = frame.positionMs / 1000 - trackWindowS * playheadFrac;
	const pxPerS = w / trackWindowS;

	const design = frame.waveformDesign ?? 'tri-band';
	const waveHeight = frame.waveHeight ?? 'full';
	// DECKUX-42: snapped Gothic blocks blit at a whole pixel, and the grid
	// rounds through the same offset, so a block edge and its beat line share
	// a pixel while the row scrolls.
	const originPx =
		design === 'blocks' && (frame.blocksSnap ?? BLOCKS_CFG.SNAP_DEFAULT) ? Math.round(tLeft * pxPerS) : undefined;
	// STRUCT-05: section bodies ride in the cached band image, under the
	// waveform in every design (tri-band, mono, line, blocks); only the (crisp,
	// sticky) labels paint per frame, after the master downbeat overlay.
	// The painter module loads on first use (sections-lazy.svelte.ts keeps it
	// out of the "/" first-paint bundle); until it lands this frame paints no
	// bands and the caller's effect re-runs when it does.
	const sectionsApi = sectionsApiFor(frame.showSections === true && frame.anlz !== null);
	const spans =
		sectionsApi !== null && frame.anlz !== null ? sectionsApi.sectionSpans(frame.anlz.phrases) : null;
	const sectionsMainStyle = frame.sectionsMainStyle ?? 'm1_tint';
	// DECKUX-16564: the master click track, derived only from the trusted MASTER grid plus this
	// deck's own position and pitch, so a row with no (or failed) local analysis still shows the
	// master's pulse; painted right after the background, BEHIND the waveform.
	if (durS > 0 && frame.masterBeatGhost !== undefined && frame.masterBeatGhost !== null) {
		// Skip ghost downbeats when the stronger Beat Sync Max overlay is
		// about to paint those same lines.
		const includeDownbeats = frame.masterDownbeatOverlay == null;
		drawMasterGridGhost(
			ctx,
			frame.masterBeatGhost,
			tLeft,
			pxPerS,
			w,
			h,
			includeDownbeats,
			frame.clickTrackShow ?? CLICK_TRACK_SHOW_ALL
		);
	}
	if (frame.body != null) {
		frame.body(ctx);
	} else if (frame.anlz !== null && durS > 0) {
		const curve = blocksCurveFor(frame.anlz);
		const blocks: BlocksSpec = {
			curve,
			variant: frame.blocksVariant ?? _defaultVariant(curve),
			beatPeriodS: beatPeriodS(frame.anlz.beatgrid?.beats),
			mirrored: (frame.blocksMirrored ?? true) && waveHeight === 'full',
			snap: frame.blocksSnap ?? BLOCKS_CFG.SNAP_DEFAULT,
			// Only a grid the row paints: block edges then sit on its lines.
			beats: shouldPaintBeatGrid(frame.anlz) ? frame.anlz.beatgrid.beats : null,
			barPhaseUntrusted: frame.anlz.beatgrid?.bar_phase_untrusted === true
		};
		const cachePxPerS = frame.cacheWindowS === undefined ? pxPerS : w / (frame.cacheWindowS * pitch);
		_drawCachedBands(
			ctx,
			frame.anlz.waveform,
			sectionsApi,
			spans,
			tLeft,
			pxPerS,
			durS,
			w,
			h,
			palette,
			design,
			blocks,
			frame.bandGains ?? null,
			cachePxPerS,
			originPx,
			waveHeight,
			sectionsMainStyle
		);
	}
	if (durS > 0 && frame.masterDownbeatOverlay !== undefined && frame.masterDownbeatOverlay !== null) {
		drawMasterDownbeatOverlay(ctx, frame.masterDownbeatOverlay, tLeft, pxPerS, w, h);
	}
	if (frame.anlz !== null && durS > 0) {
		if (sectionsApi !== null && spans !== null && frame.sectionLabels !== false) {
			sectionsApi.drawSectionLabels(
				ctx,
				spans,
				tLeft,
				pxPerS,
				w,
				palette.sections,
				MARKER_BAND_PX,
				sectionsMainStyle,
				h
			);
			if (frame.sectionsStickyTitle === true) {
				sectionsApi.drawStickySectionTitle(ctx, spans, frame.positionMs, palette.sections, sectionsMainStyle, h);
			}
			if (frame.sectionsNextCountdown === true) {
				const beats = frame.anlz.beatgrid?.beats;
				const countdown =
					beats === undefined
						? null
						: sectionsApi.nextDropCountdown(spans, frame.positionMs, sectionsApi.beatTimesMs(beats));
				sectionsApi.drawNextDropCountdown(ctx, countdown, playheadFrac * w, h, palette.sections);
			}
		}
		const cueMarkers = frame.cueMarkers ?? ALL_CUE_MARKERS_VISIBLE;
		if (cueMarkers.loop) {
			drawLoopRegion(ctx, frame.loop, (ms) => (ms / 1000 - tLeft) * pxPerS, w, h);
		}
		// Loop cue bands paint as background, before the beat grid/phrases they
		// would otherwise blank out for their span; point cue markers stay in
		// the foreground, after them (discussion_r3918219289).
		drawLoopCueBands(ctx, frame.anlz.cues, tLeft, pxPerS, w, palette, MARKER_BAND_PX, cueMarkers);
		if (shouldPaintBeatGrid(frame.anlz)) {
			_drawBeatGrid(
				ctx,
				frame.anlz.beatgrid.beats,
				tLeft,
				pxPerS,
				w,
				h,
				palette,
				frame.anlz.beatgrid.bar_phase_untrusted === true,
				originPx,
				frame.gridLines ?? 'beats_bars'
			);
			if (frame.hideTempo === true) {
				// show_tempo_lane is off: nothing about tempo on this row.
			} else if (frame.tempo != null) {
				drawTempoCurve(
					ctx,
					frame.tempo,
					tLeft,
					pxPerS,
					w,
					{ top: VOCAL_BAR_PX + 1, height: h / 3, lineWidth: 2, iconPx: 16 },
					frame.tempoColors ?? TEMPO_LANE_COLORS.dark,
					frame.tempoScale ?? 'fixed_10'
				);
			} else {
				_drawTempoChanges(ctx, frame.anlz.tempo_changes, tLeft, pxPerS, w, h, palette);
			}
		}
		drawPhraseMarkers(ctx, frame.anlz.phrases, tLeft, pxPerS, w, palette);
		drawPointCueMarkers(ctx, frame.anlz.cues, tLeft, pxPerS, w, palette, cueMarkers);
		if (frame.hideVocals !== true) {
			_drawVocals(ctx, frame.anlz, tLeft, pxPerS, w, frame.palette.vocal);
		}
	}
	if (frame.planCurves !== undefined && frame.planCurves !== null) {
		drawPlanCurves(ctx, frame.planCurves, palette, tLeft, pxPerS, w, h);
	}
	drawPlayhead(ctx, w, h, frame.playheadTone ?? 'now', frame.playheadTimeMs ?? 0, playheadFrac);
	if (frame.ghostSeekMs !== undefined && frame.ghostSeekMs !== null && frame.ghostSeekVisible === true) {
		drawGhostSeekPlayhead(ctx, frame.ghostSeekMs, tLeft, pxPerS, w, h);
	}
	const slipX = slipWindowX(
		{ slip_active: true, slip_position_ms: frame.slipMs ?? null, duration_ms: frame.durationMs },
		tLeft,
		pxPerS,
		w
	);
	if (slipX !== null) drawSlipMarker(ctx, slipX, h, PLAYHEAD_COLORS.now);
}

export function resolveStripWaveformKind(
	waveformKind: 'tri' | 'mono',
	design: WaveformDesign
): 'tri' | 'mono' {
	if (design === 'mono') return 'mono';
	return waveformKind;
}

export interface StemWaveRowFrame {
	envelope: Float32Array | readonly number[];
	/** Main-row scroll: track seconds x (width / (windowS x pitch)). */
	scrollPx: number;
	/** The main row's zoom window and playhead place (WaveRowFrame). Required:
	 * a stem row drawn at a guessed scale would disagree with the waveform. */
	windowS: number;
	playheadFrac: number;
	/** Whole-track duration the envelope spans, in ms. */
	durationMs: number | null;
	/** Deck pitch, the same rate the main row scales its window by. */
	pitch: number;
	width: number;
	height: number;
	color: string;
	/** Paint alpha 0..1: 1 audible, STEM_WAVE_ROW_SILENT_ALPHA muted or silenced (issue #10318). */
	alpha: number;
	/** Clear the row first; default true. False when it paints as the main row's body over its background. */
	clear?: boolean;
}

/** Paint one stem mini-waveform row synced to the main wavestack scroll model.
 * The envelope spans the WHOLE track, so one point is durationS / points of
 * track time, drawn at the main row's px-per-second (Codex P1 on #3645). */
export function drawStemWaveRow(ctx: CanvasRenderingContext2D, frame: StemWaveRowFrame): void {
	const { envelope, scrollPx, durationMs, pitch, width, height, color, windowS, playheadFrac, alpha } =
		frame;
	if (!Number.isFinite(windowS) || windowS <= 0) {
		throw new RangeError(`drawStemWaveRow: windowS must be finite and > 0, got ${windowS}`);
	}
	if (!Number.isFinite(playheadFrac) || playheadFrac < 0 || playheadFrac > 1) {
		throw new RangeError(`drawStemWaveRow: playheadFrac must be within 0..1, got ${playheadFrac}`);
	}
	if (!Number.isFinite(alpha) || alpha < 0 || alpha > 1) {
		throw new RangeError(`drawStemWaveRow: alpha must be within 0..1, got ${alpha}`);
	}
	if (frame.clear !== false) ctx.clearRect(0, 0, width, height);
	if (envelope.length === 0 || width <= 0 || height <= 0) return;
	if (durationMs === null || !(durationMs > 0) || !(pitch > 0)) return;

	const points = envelope.length;
	const pxPerS = width / (windowS * pitch);
	const pxPerPoint = ((durationMs / 1000) * pxPerS) / points;
	const startPx = scrollPx - width * playheadFrac;

	const prevAlpha = ctx.globalAlpha;
	ctx.globalAlpha = alpha;
	ctx.fillStyle = color;
	for (let x = 0; x < width; x++) {
		const trackPx = startPx + x;
		const idx = Math.floor(trackPx / pxPerPoint);
		if (idx < 0 || idx >= points) continue;
		// DECKUX-16127: a pixel covering several points draws their max, so a
		// length-scaled envelope never drops the peak between two samples.
		const end = Math.min(points, Math.max(idx + 1, Math.floor((trackPx + 1) / pxPerPoint)));
		let amp = envelope[idx];
		for (let i = idx + 1; i < end; i++) if (envelope[i] > amp) amp = envelope[i];
		if (!Number.isFinite(amp) || amp <= 0) continue;
		const barH = Math.max(1, Math.round(amp * (height - 1)));
		const y = Math.round((height - barH) / 2);
		ctx.fillRect(x, y, 1, barH);
	}
	ctx.globalAlpha = prevAlpha;
}

// ----------------------------------------------------------- _helpers

function _bucketMax(values: number[], p0: number, p1: number): number {
	let max = 0;
	for (let i = p0; i <= p1; i++) {
		const v = values[i];
		if (v > max) max = v;
	}
	return max;
}

const _amp = ampOf;

function _mirrorRect(path: Path2D, x: number, centerY: number, halfHeight: number): void {
	path.rect(x, centerY - halfHeight, 1, halfHeight * 2);
}

/** Every section color the cached band image bakes in, memoized per palette
 * object so the per-frame cache check builds no new string for it. */
const _sectionKeys = new WeakMap<SectionPalette, string>();
function _sectionPaletteKey(p: SectionPalette): string {
	let key = _sectionKeys.get(p);
	if (key === undefined) {
		key = `${p.edge}|${p.rise}|${p.drop}|${p.calm}|${p.body}|${p.neutral}|${p.text}`;
		_sectionKeys.set(p, key);
	}
	return key;
}

function _sectionImageKey(
	sections: readonly SectionSpan[] | null,
	palette: WavePalette,
	mainStyle: SectionsMainStyle
): string {
	if (sections === null) return '';
	return `${_sectionPaletteKey(palette.sections)}:${mainStyle}`;
}

const M2_MID_FILL = 'rgba(255,255,255,0.35)';
const M2_HIGH_FILL = 'rgba(255,255,255,0.7)';

function _m2Recolor(
	recolor: SectionRecolorCtx | null,
	x: number,
	band: 'low' | 'mid' | 'high',
	defaultFill: string
): string {
	if (recolor === null) return defaultFill;
	const span = sectionSpanAtTime(recolor.spans, x / recolor.pxPerS);
	if (span === null) return defaultFill;
	if (band === 'mid') return M2_MID_FILL;
	if (band === 'high') return M2_HIGH_FILL;
	return recolor.sectionsPalette[span.family];
}

/** Within this of 1 a band gain is drawn as untouched: far below one pixel
 * of height on any row, and it absorbs float noise in a flat strip's response. */
const UNITY_GAIN_EPS = 1e-6;

function isUnityGains(g: BandGains): boolean {
	return (
		Math.abs(g.low - 1) < UNITY_GAIN_EPS &&
		Math.abs(g.mid - 1) < UNITY_GAIN_EPS &&
		Math.abs(g.high - 1) < UNITY_GAIN_EPS
	);
}

/** A baked image's gains, as the drawn half-height they produce in half-pixel
 * steps of that image (`h` css px tall). Any gain move that shifts a bar
 * by half a pixel or more rebuilds; float jitter below that, which could not
 * change a pixel, reuses the image instead of a full-track rebuild per state
 * message. */
function _bakedGainsKey(g: BandGains, h: number): string {
	const halfSteps = 2 * ((h - MARKER_BAND_PX) / 2 - 1);
	const q = (gain: number): number => Math.round(bandHeightScale(gain) * halfSteps);
	return `${q(g.low)}:${q(g.mid)}:${q(g.high)}`;
}

function _drawCachedBands(
	ctx: CanvasRenderingContext2D,
	waveform: AnlzWaveform,
	sectionsApi: SectionsApi | null,
	sections: readonly SectionSpan[] | null,
	tLeft: number,
	pxPerS: number,
	durS: number,
	w: number,
	h: number,
	palette: WavePalette,
	design: WaveformDesign,
	blocks: BlocksSpec,
	gains: BandGains | null,
	cachePxPerS: number = pxPerS,
	originPx?: number,
	waveHeight: WaveHeight = 'full',
	sectionsMainStyle: SectionsMainStyle = 'm1_tint'
): void {
	const sectionKey = _sectionImageKey(sections, palette, sectionsMainStyle);
	const sectionRecolor: SectionRecolorCtx | null =
		sections !== null && sectionsMainStyle === 'm2_recolor'
			? { spans: sections, sectionsPalette: palette.sections, pxPerS: cachePxPerS }
			: null;
	// Separable bands: a tri-band payload in a bar design. A 'mono' payload has
	// heights only, so no band to scale; the line, blocks and rgb designs combine
	// the three bands per column, so their gains are baked into the build.
	// Unity gains (every knob centred, the common case) take the single
	// combined image, so a flat deck costs exactly what it did before.
	const scaled = gains !== null && !isUnityGains(gains) && waveform.kind !== 'mono';
	const layered = scaled && design !== 'line' && design !== 'blocks' && design !== 'rgb';
	const bakedGains = scaled && !layered ? gains : null;

	const snapApi = blockSnapApiFor(design === 'blocks' && blocks.snap);
	const snapStride =
		snapApi !== null && blocks.beats !== null
			? beatLineStrideForWindow(blocks.beats, tLeft, pxPerS, w)
			: undefined;
	// Node painter tests intentionally provide only Path2D. Browser production
	// always has document, while this direct branch keeps those geometry tests
	// exercising the same real bucket painter without a fake DOM canvas.
	if (typeof document === 'undefined') {
		if (layered) {
			for (const band of BAND_ORDER) {
				drawBandLayer(
					ctx,
					waveform,
					w,
					h,
					palette,
					design,
					band,
					gains![band],
					0,
					w,
					waveHeight,
					sectionRecolor
				);
			}
			return;
		}
		if (sectionsApi !== null && sections !== null) {
			sectionsApi.drawSectionBands(
				ctx,
				sections,
				tLeft,
				pxPerS,
				w,
				h,
				palette.sections,
				MARKER_BAND_PX,
				sectionsMainStyle
			);
		}
		const gainedWf =
			bakedGains === null ? waveform : { ...waveform, detail: _gainedBands(waveform.detail, bakedGains) };
		const cols =
			design === 'blocks'
				? _blockColumns(gainedWf, pxPerS, w, design, blocks, _edgesFor(snapApi, waveform, pxPerS, durS, w, blocks, snapStride), waveform)
				: null;
		_drawBands(
			ctx,
			waveform,
			pxPerS,
			durS,
			w,
			h,
			palette,
			design,
			blocks,
			MARKER_BAND_PX,
			{ x0: 0, x1: w, blockColumns: cols },
			bakedGains,
			waveHeight,
			sectionRecolor
		);
		return;
	}

	if (layered) {
		const snapKey = snapApi === null ? 'u' : snapApi.beatsVersion(blocks.beats, blocks.barPhaseUntrusted);
		// PERF-PAINT-10529: live row height is not in the layer cache key; it reuses
		// tiles via keepBuiltHeight / blitBandLayers, same as the combined image.
		const key = waveBandCacheKey({
			design,
			blocks,
			snapKey,
			w,
			h: 0,
			palette,
			sectionKey,
			waveHeight
		});
		const layers = cachedBandLayers(
			waveform,
			key,
			cachePxPerS,
			durS,
			h,
			palette,
			design,
			bandImageScaleReusable,
			BAND_CACHE_CFG.TILE_PX,
			{ ratio: BAND_CACHE_CFG.HEIGHT_REUSE_RATIO, settleFrames: BAND_CACHE_CFG.HEIGHT_SETTLE_FRAMES },
			waveHeight,
			sectionRecolor
		);
		blitBandLayers(ctx, layers, gains!, tLeft, pxPerS, w, h, design);
		return;
	}
	// Snapped edges follow the beat grid itself, not only its period, so a grid
	// edit (a new beats array) rebuilds the image; live stride is keyed separately.
	const snapKey =
		snapApi === null
			? 'u'
			: snapStride === undefined
				? snapApi.beatsVersion(blocks.beats, blocks.barPhaseUntrusted)
				: `${snapApi.beatsVersion(blocks.beats, blocks.barPhaseUntrusted)}:st${snapStride}`;
	let image = _bandImages.get(waveform);
	// PERF-PAINT-10529: height is not in the key; a reused image keeps its built
	// height and baked gains quantize against it.
	const heightOk =
		image !== undefined &&
		keepBuiltHeight(image, h, BAND_CACHE_CFG.HEIGHT_REUSE_RATIO, BAND_CACHE_CFG.HEIGHT_SETTLE_FRAMES);
	const keyH = heightOk && image !== undefined ? image.h : h;
	const bakedKey = bakedGains === null ? '' : `:${_bakedGainsKey(bakedGains, keyH)}`;
	const key = waveBandCacheKey({
		design,
		blocks,
		snapKey,
		w,
		h: keyH,
		palette,
		sectionKey,
		waveHeight,
		bakedKey
	});
	if (
		image === undefined ||
		!heightOk ||
		image.key !== key ||
		image.sections !== sections ||
		!bandImageScaleReusable(image.pxPerS, cachePxPerS)
	) {
		image = {
			tiles: new Map(),
			fullW: Math.max(1, Math.ceil(durS * cachePxPerS)),
			key,
			pxPerS: cachePxPerS,
			sections,
			blocks: null,
			h,
			liveH: h,
			liveFrames: 0
		};
		_bandImages.set(waveform, image);
	}
	// The visible span in image px, then each tile it touches.
	const scale = pxPerS / image.pxPerS;
	const tStart = Math.max(0, tLeft);
	const tEnd = Math.min(durS, tLeft + w / pxPerS);
	if (!(tEnd > tStart)) return;
	const tile = BAND_CACHE_CFG.TILE_PX;
	const first = Math.floor((tStart * image.pxPerS) / tile);
	// The last tile is the one holding the final visible image px. Ceiling minus
	// one keeps a tEnd that lands exactly on a tile edge from allocating the
	// zero-width tile that starts there (Sol P1 on PR #6786).
	const last = Math.min(Math.ceil(image.fullW / tile) - 1, Math.ceil((tEnd * image.pxPerS) / tile) - 1);
	// Gothic and mono bars are 2px marks on a 3px pitch. A fractional dest x,
	// or the retina scale on a 1x cache, blends each bar with the transparent
	// gap. Those partial columns travel with the scroll as lighter bands, and
	// they read loudest on a light face. The scroll origin snaps to a device
	// pixel (half a device pixel at most, so the playhead sample stays put),
	// one snap for the whole row so every tile shares it, and smoothing stays
	// off for the blit, so a bar is either covered or not.
	const deviceScale = _deviceScale(ctx);
	const origin = _snapDevicePx(-tLeft * pxPerS, deviceScale);
	const smooth = ctx.imageSmoothingEnabled;
	ctx.imageSmoothingEnabled = false;
	for (let i = first; i <= last; i++) {
		let canvas = image.tiles.get(i);
		if (canvas === undefined) {
			canvas = _buildBandTile(
				image,
				i,
				waveform,
				sectionsApi,
				sections,
				durS,
				image.h,
				palette,
				design,
				blocks,
				snapApi,
				bakedGains,
				snapStride,
				waveHeight,
				sectionsMainStyle,
				sectionRecolor
			);
			image.tiles.set(i, canvas);
		}
		const x0 = i * tile;
		// Destination edges land on whole device px: two tiles blitted at a
		// fractional x each anti-alias the shared column to part coverage, and
		// a real canvas shows that as a seam (Sentry on PR #6786, caught by
		// tests/e2e/wave-band-tiles.spec.ts). Every tile shares the same snapped
		// origin, so they move together, edge to edge.
		// PERF-PAINT-10529: rows map by the built height below the marker strip.
		const k = bandHeightScaleFor(image.h, h);
		const dy = MARKER_BAND_PX * (1 - k);
		const dh = canvas.height * k;
		if (scale === 1 && image.h !== h) {
			const dx = originPx === undefined ? origin + x0 : x0 - originPx;
			ctx.drawImage(canvas, 0, 0, canvas.width, canvas.height, dx, dy, canvas.width, dh);
			continue;
		}
		if (scale === 1) {
			// DECKUX-42: snapped Gothic blocks share main's whole-pixel origin with the beat grid.
			ctx.drawImage(canvas, originPx === undefined ? origin + x0 : x0 - originPx, 0);
			continue;
		}
		// Scaled blit of only the visible part of this tile.
		const sx = Math.max(x0, tStart * image.pxPerS);
		const sxEnd = Math.min(x0 + canvas.width, tEnd * image.pxPerS);
		const sw = sxEnd - sx;
		if (!(sw > 0)) continue;
		const dLeft = _snapDevicePx(origin + sx * scale, deviceScale);
		const dRight = _snapDevicePx(origin + sxEnd * scale, deviceScale);
		if (dRight > dLeft) ctx.drawImage(canvas, sx - x0, 0, sw, canvas.height, dLeft, dy, dRight - dLeft, dh);
	}
	ctx.imageSmoothingEnabled = smooth;
}

/** Device-pixel scale of a context WaveRow has already set to the DPR. */
function _deviceScale(ctx: CanvasRenderingContext2D): number {
	if (typeof ctx.getTransform !== 'function') return 1;
	const scale = ctx.getTransform()?.a;
	return Number.isFinite(scale) && scale > 0 ? scale : 1;
}

/** Round a CSS-pixel position onto a whole device pixel. */
function _snapDevicePx(cssPx: number, deviceScale: number): number {
	return Math.round(cssPx * deviceScale) / deviceScale;
}

/** True when an image built at `builtPxPerS` may be drawn at `livePxPerS`. */
export function bandImageScaleReusable(builtPxPerS: number, livePxPerS: number): boolean {
	return Math.abs(livePxPerS / builtPxPerS - 1) <= BAND_CACHE_CFG.PITCH_TOLERANCE;
}

/** Paint tile `index` of the whole-track band image: the same pixels the
 * whole image had at x in [index * TILE_PX, +TILE_PX). */
function _buildBandTile(
	image: WaveBandImage,
	index: number,
	waveform: AnlzWaveform,
	sectionsApi: SectionsApi | null,
	sections: readonly SectionSpan[] | null,
	durS: number,
	h: number,
	palette: WavePalette,
	design: WaveformDesign,
	blocks: BlocksSpec,
	snapApi: BlockSnapApi | null,
	bakedGains: BandGains | null,
	snapStride?: number,
	waveHeight: WaveHeight = 'full',
	sectionsMainStyle: SectionsMainStyle = 'm1_tint',
	sectionRecolor: SectionRecolorCtx | null = null
): HTMLCanvasElement {
	if (typeof document === 'undefined') {
		throw new Error('wave band cache requires a browser canvas');
	}
	const x0 = index * BAND_CACHE_CFG.TILE_PX;
	const tileW = Math.min(BAND_CACHE_CFG.TILE_PX, image.fullW - x0);
	const canvas = document.createElement('canvas');
	canvas.width = tileW;
	canvas.height = h;
	const ctx = canvas.getContext('2d');
	if (ctx === null) throw new Error('wave band cache: 2d context unavailable');
	if (sectionsApi !== null && sections !== null) {
		sectionsApi.drawSectionBands(
			ctx,
			sections,
			x0 / image.pxPerS,
			image.pxPerS,
			tileW,
			h,
			palette.sections,
			MARKER_BAND_PX,
			sectionsMainStyle
		);
	}
	const tileRecolor: SectionRecolorCtx | null =
		sectionRecolor === null
			? null
			: { spans: sectionRecolor.spans, sectionsPalette: sectionRecolor.sectionsPalette, pxPerS: image.pxPerS };
	if (design === 'blocks' && image.blocks === null) {
		const wf =
			bakedGains === null
				? waveform
				: { ...waveform, detail: _gainedBands(waveform.detail, bakedGains) };
		image.blocks = _blockColumns(
			wf,
			image.pxPerS,
			image.fullW,
			design,
			blocks,
			_edgesFor(snapApi, waveform, image.pxPerS, durS, image.fullW, blocks, snapStride),
			waveform
		);
	}
	_drawBands(
		ctx,
		waveform,
		image.pxPerS,
		durS,
		image.fullW,
		h,
		palette,
		design,
		blocks,
		MARKER_BAND_PX,
		{
			x0,
			x1: x0 + tileW,
			blockColumns: image.blocks
		},
		bakedGains,
		waveHeight,
		tileRecolor
	);
	return canvas;
}

/** The band image / band layer cache key: everything baked into a tile. WAVEQS-11733 adds the height mode. */
export function waveBandCacheKey(p: {
	design: WaveformDesign;
	blocks: Pick<BlocksSpec, 'curve' | 'variant' | 'beatPeriodS' | 'mirrored'>;
	snapKey: string;
	w: number;
	h: number;
	palette: BandPalette;
	sectionKey: string;
	waveHeight: WaveHeight;
	bakedKey?: string;
}): string {
	const { design, blocks, snapKey, w, h, palette, sectionKey, waveHeight, bakedKey = '' } = p;
	return `${design}:${blocks.curve}:${blocks.variant}:${blocks.beatPeriodS}:${blocks.mirrored}:${waveHeight}:${snapKey}:${w}:${h}:${palette.low}:${palette.mid}:${palette.high}:${palette.mono}:${sectionKey}${bakedKey}`;
}

/** The deck row's band shading for a whole waveform across `w` px, with no
 * cache, overlays or playhead: the Settings waveform preview paints through
 * this (W15, Tue 6 Oct 2026), so the thumbnail and the deck share ONE
 * shading path for every design x palette and cannot drift. `topPx` is the
 * empty band above the bands; the deck row reserves MARKER_BAND_PX there for
 * cue markers, a thumbnail passes 0. Blocks use the deck default for a
 * rekordbox-analysed waveform: true-peak curve, default variant, mirrored,
 * on the fixed pitch: the thumbnail has no duration to find changes with. */
export function drawWaveBands(
	ctx: CanvasRenderingContext2D,
	waveform: AnlzWaveform,
	w: number,
	h: number,
	palette: BandPalette,
	design: WaveformDesign,
	topPx: number = MARKER_BAND_PX,
	waveHeight: WaveHeight = 'full'
): void {
	_drawBands(ctx, waveform, w, 1, w, h, palette, design, undefined, topPx, null, null, waveHeight);
}

/** The palette entries the band painters read. */
export type BandPalette = Pick<WavePalette, 'low' | 'mid' | 'high' | 'mono'>;

/** Build the transparent full-track band image once, never per animation frame. */
function _drawBands(
	ctx: CanvasRenderingContext2D,
	waveform: AnlzWaveform,
	pxPerS: number,
	durS: number,
	w: number,
	h: number,
	palette: BandPalette,
	design: WaveformDesign,
	blocks: BlocksSpec = _DEFAULT_BLOCKS,
	topPx: number = MARKER_BAND_PX,
	span: BandSpan | null = null,
	bakedGains: BandGains | null = null,
	waveHeight: WaveHeight = 'full',
	sectionRecolor: SectionRecolorCtx | null = null
): void {
	const bands = waveform.detail;
	const n = bands.length;
	if (n === 0) return;
	// A tile paints columns [x0, x1) of the full-width image at its own x 0.
	const x0 = span === null ? 0 : span.x0;
	const x1 = span === null ? w : Math.min(w, span.x1);
	const centerY = topPx + (h - topPx) / 2;
	const halfH = (h - topPx) / 2 - 1;
	const half = waveHeight === 'half';
	const baseY = h;
	const fullH = h - topPx - 1;
	const bar = (path: Path2D, px: number, a: number, style = 1): void => {
		if (half) upRect(path, px, baseY, a * fullH * style);
		else _mirrorRect(path, px, centerY, a * halfH * style);
	};
	const paintCol = (path: Path2D, px: number, amp: number, style: number, fill: string): void => {
		if (amp <= 0) return;
		if (sectionRecolor !== null) {
			ctx.globalAlpha = 1;
			ctx.fillStyle = fill;
			if (half) {
				const bh = amp * fullH * style;
				ctx.fillRect(px, baseY - bh, 1, bh);
			} else {
				const hh = amp * halfH * style;
				ctx.fillRect(px, centerY - hh, 1, hh * 2);
			}
			return;
		}
		bar(path, px, amp, style);
	};
	const mono = design === 'mono' || waveform.kind === 'mono';
	const line = design === 'line';
	const rgb = design === 'rgb';
	const norms = bandNormsFor(waveform);
	// Mono payloads mix all three arrays into one height, so normalize by
	// the loudest band's p99 rather than any single band's.
	const monoNorm = Math.max(norms.low, norms.mid, norms.high);

	if (design === 'blocks') {
		// True peaks, not p99 (B5), for rekordbox waveforms: a block is a bucket
		// MAX of several points, so p99 puts loud sections past full scale.
		let cols = span?.blockColumns;
		if (cols === null || cols === undefined) {
			const wf =
				bakedGains === null
					? waveform
					: { ...waveform, detail: _gainedBands(bands, bakedGains) };
			cols = _blockColumns(wf, pxPerS, w, design, blocks, undefined, waveform);
		}
		if (bakedGains !== null) {
			for (let b = 0; b < cols.heights.length; b++) cols.heights[b] = Math.min(1, cols.heights[b]);
		}
		const e = cols.edges;
		const range =
			e === undefined
				? { from: Math.floor(x0 / BLOCK_PITCH_PX), to: Math.ceil(x1 / BLOCK_PITCH_PX), offsetPx: x0 }
				: { from: _blockAt(e, x0), to: _blockAt(e, x1 - 1) + 1, offsetPx: x0 };
		if (blocks.mirrored && !half)
			paintStackedBlocks(ctx, cols.heights, cols.shares, centerY, halfH, palette, true, range, e, sectionRecolor);
		else
			paintStackedBlocks(
				ctx,
				cols.heights,
				cols.shares,
				h,
				h - topPx - 1,
				palette,
				false,
				range,
				e,
				sectionRecolor
			);
		return;
	}

	const lowPath = new Path2D();
	const midPath = new Path2D();
	const highPath = new Path2D();
	const linePath = new Path2D();
	const rgbPaths = new Map<string, Path2D>();
	let lineStarted = false;
	/** The line design's top and bottom y at image column x. */
	const lineYs = (x: number): [number, number] => {
		const p0 = Math.max(0, Math.floor((x / w) * n));
		const p1 = Math.min(n - 1, Math.max(p0, Math.ceil(((x + 1) / w) * n) - 1));
		const v = Math.min(
			1,
			Math.max(
				_amp(_bucketMax(bands.low, p0, p1), monoNorm) * bandHeightScale(bakedGains?.low ?? 1),
				_amp(_bucketMax(bands.mid, p0, p1), monoNorm) * bandHeightScale(bakedGains?.mid ?? 1),
				_amp(_bucketMax(bands.high, p0, p1), monoNorm) * bandHeightScale(bakedGains?.high ?? 1)
			)
		);
		return half ? [baseY - v * fullH, baseY] : [centerY - v * halfH, centerY + v * halfH];
	};
	// A tile's line joins its neighbors: it starts from the previous column's
	// bottom and (below) runs on into the next column's top, exactly the
	// segments the whole-track path draws across the tile edge, so the two
	// tiles overlap there instead of each stopping short (WAVEZOOM-01).
	if (line && x0 > 0) {
		linePath.moveTo(-1, lineYs(x0 - 1)[1]);
		lineStarted = true;
	}

	for (let x = x0; x < x1; x++) {
		const p0 = Math.max(0, Math.floor((x / w) * n));
		const p1 = Math.min(n - 1, Math.max(p0, Math.ceil(((x + 1) / w) * n) - 1));
		const px = x - x0;
		if (line) {
			const [yTop, yBot] = lineYs(x);
			if (sectionRecolor !== null) {
				ctx.globalAlpha = 1;
				ctx.strokeStyle = _m2Recolor(sectionRecolor, x, 'low', palette.mono);
				ctx.lineWidth = 1.5;
				ctx.beginPath();
				ctx.moveTo(px, yTop);
				ctx.lineTo(px, yBot);
				ctx.stroke();
				continue;
			}
			if (!lineStarted) {
				linePath.moveTo(px, yTop);
				lineStarted = true;
			} else {
				linePath.lineTo(px, yTop);
			}
			linePath.lineTo(px, yBot);
			continue;
		}
		if (mono) {
			// Heights only (PWAV/PWV3): the contract does not pin which band
			// array carries them, so take the per-point max across all three.
			const v = ampOf(
				Math.max(
					bucketMax(bands.low, p0, p1),
					bucketMax(bands.mid, p0, p1),
					bucketMax(bands.high, p0, p1)
				),
				monoNorm
			);
			if (v > 0) {
				paintCol(lowPath, px, v, 1, _m2Recolor(sectionRecolor, x, 'low', palette.mono));
			}
			continue;
		}
		const lo = Math.min(1, _amp(_bucketMax(bands.low, p0, p1), norms.low) * bandHeightScale(bakedGains?.low ?? 1));
		const mi = Math.min(1, _amp(_bucketMax(bands.mid, p0, p1), norms.mid) * bandHeightScale(bakedGains?.mid ?? 1));
		const hi = Math.min(1, _amp(_bucketMax(bands.high, p0, p1), norms.high) * bandHeightScale(bakedGains?.high ?? 1));
		if (rgb) {
			// One envelope at the tri-band union height, coloured by band balance.
			const v = Math.min(1, Math.max(lo, mi * MID_BAND_SCALE, hi * HIGH_BAND_SCALE));
			const inSection =
				sectionRecolor !== null && sectionSpanAtTime(sectionRecolor.spans, x / sectionRecolor.pxPerS) !== null;
			const color =
				inSection && sectionRecolor !== null
					? sectionRecolor.sectionsPalette[sectionSpanAtTime(sectionRecolor.spans, x / sectionRecolor.pxPerS)!.family]
					: rgbColumnColor({ low: lo, mid: mi, high: hi });
			if (v > 0 && color !== null) {
				if (sectionRecolor !== null) {
					paintCol(lowPath, px, v, 1, color);
					continue;
				}
				let path = rgbPaths.get(color);
				if (path === undefined) {
					path = new Path2D();
					rgbPaths.set(color, path);
				}
				bar(path, px, v);
			}
			continue;
		}
		if (lo > 0) paintCol(lowPath, px, lo, 1, _m2Recolor(sectionRecolor, x, 'low', palette.low));
		if (mi > 0) paintCol(midPath, px, mi, MID_BAND_SCALE, _m2Recolor(sectionRecolor, x, 'mid', palette.mid));
		if (hi > 0) paintCol(highPath, px, hi, HIGH_BAND_SCALE, _m2Recolor(sectionRecolor, x, 'high', palette.high));
	}

	if (line) {
		if (sectionRecolor !== null) return;
		if (lineStarted && x1 < w) linePath.lineTo(x1 - x0, lineYs(x1)[0]);
		ctx.strokeStyle = palette.mono;
		ctx.lineWidth = 1.5;
		// linePath, not lowPath: the line loop never adds to lowPath, so the
		// deck's 'line' design stroked an empty path and drew nothing (found
		// by the W15 preview parity test, Tue 6 Oct 2026).
		ctx.stroke(linePath);
		return;
	}
	if (mono) {
		if (sectionRecolor !== null) return;
		// Single-colour waveform - never synthesised tri-bands.
		ctx.fillStyle = palette.mono;
		ctx.fill(lowPath);
		return;
	}
	if (rgb) {
		if (sectionRecolor !== null) return;
		for (const [color, path] of rgbPaths) {
			ctx.fillStyle = color;
			ctx.fill(path);
		}
		return;
	}
	if (sectionRecolor !== null) return;
	ctx.fillStyle = palette.low;
	ctx.fill(lowPath);
	ctx.globalAlpha = WAVE_UPPER_BAND_ALPHA;
	ctx.fillStyle = palette.mid;
	ctx.fill(midPath);
	ctx.fillStyle = palette.high;
	ctx.fill(highPath);
	ctx.globalAlpha = 1;
}

interface BandSpan {
	x0: number;
	x1: number;
	/** The image's memoized block columns; null computes them here. */
	blockColumns: BlockColumns | null;
}

function _blockColumns(
	waveform: AnlzWaveform,
	pxPerS: number,
	w: number,
	design: WaveformDesign,
	blocks: BlocksSpec,
	edges?: Int32Array,
	/** The UNGAINED waveform: a baked gain must not move the divisors, or it cancels out. */
	normsFrom: AnlzWaveform = waveform
): BlockColumns {
	const mono = design === 'mono' || waveform.kind === 'mono';
	const divisors = _blocksDivisors(blocks.curve, normsFrom, bandNormsFor(normsFrom));
	const blocksPerBeat = blocks.beatPeriodS === null ? null : (blocks.beatPeriodS * pxPerS) / BLOCK_PITCH_PX;
	return {
		heights: blockHeights(waveform.detail, w, divisors, blocks.variant, blocksPerBeat, blocks.curve, edges),
		shares: mono ? null : blockBandShares(waveform.detail, w, divisors, edges),
		edges
	};
}

/** Last block whose left edge is at or before image px `x`. */
function _blockAt(edges: Int32Array, x: number): number {
	let lo = 0;
	let hi = edges.length - 2;
	while (lo < hi) {
		const mid = (lo + hi + 1) >> 1;
		if (edges[mid] <= x) lo = mid;
		else hi = mid - 1;
	}
	return lo;
}

function _blocksDivisors(curve: BlocksCurve, waveform: AnlzWaveform, norms: BandNorms): BandNorms {
	if (curve === 'true-peak') return bandPeaksFor(waveform);
	else if (curve === 'legacy-p99') return norms;
	const _exhaustive: never = curve;
	throw new Error(`Unhandled blocks curve: ${String(_exhaustive)}`);
}

/** WAVE-EQ-5230 for 'blocks': each band's data scaled so its gain lands on the
 * DRAWN height after the AMP_GAMMA curve (gain^(1/gamma) before v^gamma), the
 * same linear-height rule the bar designs follow. A kill drops the band out
 * of every block it led and out of the stacked shares. Built once per baked
 * image, never per frame. */
function _gainedBands(bands: AnlzWaveform['detail'], g: BandGains | null): AnlzWaveform['detail'] {
	if (g === null) return bands;
	const f = (gain: number): number => Math.pow(bandHeightScale(gain), 1 / AMP_GAMMA);
	const fl = f(g.low);
	const fm = f(g.mid);
	const fh = f(g.high);
	return {
		...bands,
		low: bands.low.map((v) => v * fl),
		mid: bands.mid.map((v) => v * fm),
		high: bands.high.map((v) => v * fh)
	};
}

function _defaultVariant(curve: BlocksCurve): BlocksVariant {
	if (curve === 'true-peak') return BLOCKS_CFG.VARIANT_DEFAULT;
	else if (curve === 'legacy-p99') return BLOCKS_CFG.LEGACY_VARIANT_DEFAULT;
	const _exhaustive: never = curve;
	throw new Error(`Unhandled blocks curve: ${String(_exhaustive)}`);
}

interface BlocksSpec {
	/** From the waveform's origin (blocksCurveFor), never from its data. */
	curve: BlocksCurve;
	variant: BlocksVariant;
	beatPeriodS: number | null;
	/** true = bars mirrored about the centerline; false = one-sided. */
	mirrored: boolean;
	/** Snap block edges to changes (and to `beats` when given). */
	snap: boolean;
	/** The painted beat grid, or null when the row paints none. */
	beats: readonly AnlzBeat[] | null;
	/** The grid's bar phase is untrusted, so it thins by beat, not by bar. */
	barPhaseUntrusted: boolean;
}

const _DEFAULT_BLOCKS: BlocksSpec = {
	curve: 'true-peak',
	variant: BLOCKS_CFG.VARIANT_DEFAULT,
	beatPeriodS: null,
	mirrored: true,
	snap: false,
	beats: null,
	barPhaseUntrusted: false
};

/** Snapped block edges for a deck-row band surface `w` px wide at `pxPerS`
 * (detail point i at i*w/n), or undefined for the fixed pitch (snapper not
 * wanted or not loaded yet). Runs when a band image is BUILT, never per frame. */
function _edgesFor(
	api: BlockSnapApi | null,
	waveform: AnlzWaveform,
	pxPerS: number,
	durS: number,
	w: number,
	blocks: BlocksSpec,
	snapStride?: number
): Int32Array | undefined {
	if (api === null) return undefined;
	// Detect on the level the painter shows: its own divisors and clamp.
	const d = _blocksDivisors(blocks.curve, waveform, bandNormsFor(waveform));
	const norm = { divisor: Math.max(d.low, d.mid, d.high), clampAtOne: blocks.curve === 'legacy-p99' };
	return api.rowBlockEdges(waveform, durS, norm, w, blocks.beats, pxPerS, blocks.barPhaseUntrusted, snapStride);
}

/** The fixed-pitch layout: edge b at b x pitch, so the last block may run
 * past widthPx exactly as the painter always drew it. */
export function uniformBlockEdges(widthPx: number, pitchPx: number = BLOCK_PITCH_PX): Int32Array {
	const count = Math.ceil(widthPx / pitchPx);
	const edges = new Int32Array(count + 1);
	for (let b = 0; b <= count; b++) edges[b] = b * pitchPx;
	return edges;
}

/** Median beat period of the grid in seconds; null without a usable grid. */
export function beatPeriodS(beats: readonly AnlzBeat[] | undefined): number | null {
	if (beats === undefined || beats.length < 2) return null;
	// Called once per painted frame per deck; the grid is replaced, never
	// edited in place, so identity plus length is its version (PERF-GRID-01).
	const memo = _beatPeriodMemo.get(beats);
	if (memo !== undefined && memo.length === beats.length) return memo.period;
	const period = _medianBeatPeriodS(beats);
	_beatPeriodMemo.set(beats, { length: beats.length, period });
	return period;
}

const _beatPeriodMemo = new WeakMap<readonly AnlzBeat[], { length: number; period: number | null }>();

function _medianBeatPeriodS(beats: readonly AnlzBeat[]): number | null {
	const gaps: number[] = [];
	for (let i = 1; i < beats.length; i++) {
		const gap = beats[i].t - beats[i - 1].t;
		if (gap > 0) gaps.push(gap);
	}
	if (gaps.length === 0) return null;
	gaps.sort((a, b) => a - b);
	return gaps[Math.floor(gaps.length / 2)];
}

function _rollingWindow(values: Float32Array, i: number, half: number): [number, number] {
	return [Math.max(0, i - half), Math.min(values.length - 1, i + half)];
}

/** Per-block heights 0..1 for the 'blocks' design over a widthPx surface.
 * curve 'true-peak': `norms` must be the per-band TRUE peaks (bandPeaksFor);
 * heights are not clamped, so a smaller divisor shows up as a height above 1
 * instead of a silent full-height plateau. curve 'legacy-p99': `norms` are the
 * p99 norms (bandNormsFor), clamped at 1 as before B5. Pure (exported for
 * tests): band DATA is read, never modified. */
export function blockHeights(
	bands: AnlzWaveform['detail'],
	widthPx: number,
	norms: { low: number; mid: number; high: number },
	variant: BlocksVariant,
	blocksPerBeat: number | null,
	curve: BlocksCurve = 'true-peak',
	edges: Int32Array = uniformBlockEdges(widthPx, BLOCK_PITCH_PX)
): Float32Array {
	// legacy-p99 clamps its >1 inputs exactly as the pre-B5 painter did;
	// true-peak inputs never exceed 1, so it leaves them alone.
	const clamp = curve === 'legacy-p99' ? (v: number) => Math.min(1, v) : (v: number) => v;
	const n = bands.length;
	const count = edges.length - 1;
	const low = new Float32Array(count);
	const rest = new Float32Array(count);
	const all = new Float32Array(count);
	const monoNorm = Math.max(norms.low, norms.mid, norms.high);
	for (let b = 0; b < count; b++) {
		const p0 = Math.max(0, Math.floor((edges[b] / widthPx) * n));
		const p1 = Math.min(n - 1, Math.max(p0, Math.ceil((edges[b + 1] / widthPx) * n) - 1));
		const lo = _bucketMax(bands.low, p0, p1);
		const mi = _bucketMax(bands.mid, p0, p1);
		const hi = _bucketMax(bands.high, p0, p1);
		low[b] = clamp(lo / norms.low);
		rest[b] = clamp(Math.max(mi / norms.mid, hi / norms.high));
		all[b] = clamp(Math.max(lo, mi, hi) / monoNorm);
	}
	const out = new Float32Array(count);
	const effective =
		blocksPerBeat === null && (variant === 'contrast' || variant === 'onset' || variant === 'blend')
			? (curve === 'true-peak' ? BLOCKS_CFG.NO_GRID_VARIANT : BLOCKS_CFG.LEGACY_NO_GRID_VARIANT)
			: variant;
	if (effective === 'max') {
		for (let b = 0; b < count; b++) out[b] = all[b] > 0 ? Math.pow(all[b], AMP_GAMMA) : 0;
	} else if (effective === 'blend') {
		const lifted = blockHeights(bands, widthPx, norms, 'max', blocksPerBeat, curve, edges);
		const stretched = blockHeights(bands, widthPx, norms, 'contrast', blocksPerBeat, curve, edges);
		const k = BLOCKS_CFG.BLEND_CONTRAST;
		for (let b = 0; b < count; b++) out[b] = (1 - k) * lifted[b] + k * stretched[b];
	} else if (effective === 'kick') {
		const w = BLOCKS_CFG.KICK_LOW_WEIGHT;
		for (let b = 0; b < count; b++) {
			out[b] = Math.pow(w * low[b] + (1 - w) * rest[b], BLOCKS_CFG.KICK_GAMMA);
		}
	} else if (effective === 'contrast') {
		const half = Math.max(1, Math.round(((blocksPerBeat as number) * BLOCKS_CFG.CONTRAST_WINDOW_BEATS) / 2));
		for (let b = 0; b < count; b++) {
			const [a, z] = _rollingWindow(all, b, half);
			let lo = 1;
			let hi = 0;
			for (let i = a; i <= z; i++) {
				if (all[i] < lo) lo = all[i];
				if (all[i] > hi) hi = all[i];
			}
			out[b] = hi - lo > 1e-6 ? ((all[b] - lo) / (hi - lo)) * hi : 0;
		}
	} else if (effective === 'onset') {
		const half = Math.max(1, Math.round(((blocksPerBeat as number) * BLOCKS_CFG.ONSET_WINDOW_BEATS) / 2));
		const rise = new Float32Array(count);
		let peak = 0;
		for (let b = 0; b < count; b++) {
			const [a, z] = _rollingWindow(all, b, half);
			let sum = 0;
			for (let i = a; i <= z; i++) sum += all[i];
			rise[b] = Math.max(0, all[b] - sum / (z - a + 1));
			if (rise[b] > peak) peak = rise[b];
		}
		const f = BLOCKS_CFG.ONSET_FLOOR;
		for (let b = 0; b < count; b++) {
			const r = peak > 0 ? rise[b] / peak : 0;
			out[b] = Math.min(1, (1 - f) * r + f * all[b]);
		}
	}
	return out;
}

/** Per-block share of each band relative to the block's loudest band (0..1),
 * so a stacked block keeps its total height and shows the band mix. */
export function blockBandShares(
	bands: AnlzWaveform['detail'],
	widthPx: number,
	norms: { low: number; mid: number; high: number },
	edges: Int32Array = uniformBlockEdges(widthPx, BLOCK_PITCH_PX)
): { low: Float32Array; mid: Float32Array; high: Float32Array } {
	const n = bands.length;
	const count = edges.length - 1;
	const out = { low: new Float32Array(count), mid: new Float32Array(count), high: new Float32Array(count) };
	for (let b = 0; b < count; b++) {
		const p0 = Math.max(0, Math.floor((edges[b] / widthPx) * n));
		const p1 = Math.min(n - 1, Math.max(p0, Math.ceil((edges[b + 1] / widthPx) * n) - 1));
		const lo = Math.min(1, _bucketMax(bands.low, p0, p1) / norms.low);
		const mi = Math.min(1, _bucketMax(bands.mid, p0, p1) / norms.mid);
		const hi = Math.min(1, _bucketMax(bands.high, p0, p1) / norms.high);
		const top = Math.max(lo, mi, hi);
		if (top <= 0) continue;
		out.low[b] = lo / top;
		out.mid[b] = mi / top;
		out.high[b] = hi / top;
	}
	return out;
}

/** Paint blocks. shares null = single mono color; else stacked like
 * tri-band: low (darkest) at the block height, mid and high in front at
 * their share of it (scaled like the tri-band core). mirrored = false: bars
 * grow up from `anchorY` (the bottom baseline), at most `maxBarH` tall.
 * mirrored = true: `anchorY` is the centerline and each bar extends up to
 * `maxBarH` above AND below it. `edges` (block-layout.ts) places block b
 * at edges[b], BLOCK_GAP_PX narrower than its pitch; default the fixed pitch. */
export function paintStackedBlocks(
	ctx: CanvasRenderingContext2D,
	heights: Float32Array,
	shares: { low: Float32Array; mid: Float32Array; high: Float32Array } | null,
	anchorY: number,
	maxBarH: number,
	palette: Pick<WavePalette, 'low' | 'mid' | 'high' | 'mono'>,
	mirrored: boolean,
	range: { from: number; to: number; offsetPx: number } | null = null,
	edges?: Int32Array,
	sectionRecolor: SectionRecolorCtx | null = null
): void {
	const from = range === null ? 0 : Math.max(0, range.from);
	const to = range === null ? heights.length : Math.min(heights.length, range.to);
	const offsetPx = range === null ? 0 : range.offsetPx;
	const layers: ['low' | 'mid' | 'high', string, Float32Array | null, number][] =
		shares === null
			? [['low', palette.mono, null, 1]]
			: [
					['low', palette.low, shares.low, 1],
					['mid', palette.mid, shares.mid, MID_BAND_SCALE],
					['high', palette.high, shares.high, HIGH_BAND_SCALE]
				];
	for (const [band, color, share, scale] of layers) {
		for (let b = from; b < to; b++) {
			const frac = share === null ? 1 : share[b] * scale;
			const barH = Math.round(heights[b] * frac * maxBarH);
			if (barH <= 0) continue;
			const imgX = edges === undefined ? b * BLOCK_PITCH_PX : edges[b];
			const barW = edges === undefined ? BLOCK_BAR_PX : edges[b + 1] - edges[b] - BLOCK_GAP_PX;
			ctx.globalAlpha = 1;
			ctx.fillStyle =
				sectionRecolor !== null ? _m2Recolor(sectionRecolor, imgX, band, color) : color;
			// fillRect, not a Path2D: WebKit antialiases a path fill of these
			// 2px bars, and the partial edge pixels are the lighter bands
			// that show up once the row scrolls.
			ctx.fillRect(imgX - offsetPx, anchorY - barH, barW, mirrored ? barH * 2 : barH);
		}
	}
}

/** Mean squared difference between adjacent block heights: the 'can I see
 * individual beats' signal the variants are compared on. */
export function adjacentBlockVariance(heights: Float32Array): number {
	if (heights.length < 2) return 0;
	let sum = 0;
	for (let i = 1; i < heights.length; i++) sum += (heights[i] - heights[i - 1]) ** 2;
	return sum / (heights.length - 1);
}

function _drawTempoChanges(
	ctx: CanvasRenderingContext2D,
	changes: readonly AnlzTempoChange[] | undefined,
	tLeft: number,
	pxPerS: number,
	w: number,
	h: number,
	palette: WavePalette
): void {
	if (changes === undefined || changes.length === 0) return;
	ctx.strokeStyle = palette.phrase;
	ctx.lineWidth = 1;
	for (const change of changes) {
		const x = (change.at_s - tLeft) * pxPerS;
		if (x < -2 || x > w + 2) continue;
		ctx.beginPath();
		ctx.moveTo(x, 0);
		ctx.lineTo(x, h);
		ctx.stroke();
	}
}

function _drawBeatGrid(
	ctx: CanvasRenderingContext2D,
	beats: AnlzBeat[],
	tLeft: number,
	pxPerS: number,
	w: number,
	h: number,
	palette: WavePalette,
	barPhaseUntrusted = false,
	originPx?: number,
	gridLines: WaveGridLines = 'beats_bars'
): void {
	drawBeatGridLines(
		ctx,
		visibleBeatLines(beats, tLeft, pxPerS, w, h, barPhaseUntrusted, originPx, undefined, gridLines),
		palette.tick
	);
}

/** The one beat-line painter, shared by the deck and the Settings preview. */
export function drawBeatGridLines(
	ctx: CanvasRenderingContext2D,
	lines: readonly BeatLineGeometry[],
	color: string
): void {
	ctx.fillStyle = color;
	for (const line of lines) {
		// The low-alpha grid remains visible through the waveform. The original
		// 8px/4px beat caps are then repainted at their stronger alpha.
		ctx.globalAlpha = line.alpha;
		ctx.fillRect(line.x, line.y, line.width, line.height);
		ctx.globalAlpha = line.capAlpha;
		ctx.fillRect(line.x, line.y, line.width, line.capHeight);
	}
	ctx.globalAlpha = 1;
}

/**
 * Semi-transparent orange band over an engaged loop (Rekordbox parity).
 *
 * Surface-agnostic on purpose: `toPx` maps a track time in ms to this
 * surface's x, so the wavestack row (scrolling 24s window) and the deck
 * overview strip (whole track) share one painter and one visual language.
 * A no-op when no loop is engaged, so callers never need their own guard.
 */
export function drawLoopRegion(
	ctx: CanvasRenderingContext2D,
	loop: LoopBandSource | null,
	toPx: (ms: number) => number,
	widthPx: number,
	heightPx: number
): void {
	const band = loopBandPx(loop, toPx, widthPx, LOOP_MIN_BAND_PX);
	if (band === null) return;
	const { left, right } = band;
	ctx.fillStyle = `rgba(${LOOP_ORANGE_RGB}, ${LOOP_FILL_ALPHA})`;
	ctx.fillRect(left, 0, right - left, heightPx);
	// Edges never exceed half the band, so a narrow loop reads as one solid
	// tick rather than two edges overlapping into a wider band than it is.
	const edge = Math.max(1, Math.min(LOOP_EDGE_MAX_PX, (right - left) / 2));
	ctx.fillStyle = `rgba(${LOOP_ORANGE_RGB}, ${LOOP_EDGE_ALPHA})`;
	ctx.fillRect(left, 0, edge, heightPx);
	ctx.fillRect(right - edge, 0, edge, heightPx);
}

function _drawVocals(
	ctx: CanvasRenderingContext2D,
	anlz: AnlzData,
	tLeft: number,
	pxPerS: number,
	w: number,
	vocalColor: string
): void {
	// Four mandatory states (SPIKE-B1/B2): 'rekordbox' and 'demucs' draw
	// bars identically (demucs intensity is confidence on the same 1..4
	// ramp); no_vocals / not_analyzed draw NOTHING here (WaveRow surfaces
	// them as tooltips). vocalsOf throws on a malformed payload - a
	// contract breach must never render as 'no vocals'.
	const vocals = vocalsOf(anlz);
	if (vocals.status !== 'rekordbox' && vocals.status !== 'demucs') return;
	ctx.fillStyle = vocalColor;
	for (const region of vocals.regions) {
		const x0 = Math.max(0, (region.start_s - tLeft) * pxPerS);
		const x1 = Math.min(w, (region.end_s - tLeft) * pxPerS);
		if (x1 <= x0) continue; // fully outside the window
		ctx.globalAlpha = vocalAlpha(region.intensity);
		ctx.fillRect(x0, 0, x1 - x0, VOCAL_BAR_PX);
	}
	ctx.globalAlpha = 1;
}

/**
 * CH3/4 still get a lighter fill than --rb-bg so the opaque canvas matches
 * the gutter; the colour now comes from --rb-waverow-secondary, not a
 * hardcoded dark hex. CSS alone cannot show through.
 */
export function resolvePaintPalette(deckId: number, palette: WavePalette): WavePalette {
	if (deckId !== 3 && deckId !== 4) return palette;
	return palette.secondaryBg === palette.bg
		? palette
		: { ...palette, bg: palette.secondaryBg };
}

/** Test seam: the uncached band painter (no DOM canvas needed). */
export const __test_drawBands = _drawBands;
/** Test seam: await the lazily loaded block snapper (DECKUX-42). */
export { loadBlockSnapApi as __test_loadBlockSnap } from './block-layout-lazy.svelte';
