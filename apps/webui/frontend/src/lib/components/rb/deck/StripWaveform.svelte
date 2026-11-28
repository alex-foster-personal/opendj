<script lang="ts">
	// Strip overview waveform (~20px, SCREENSHOT-SPEC 3): native 400-point
	// PWAV preview bands from /anlz, position marker from the engine clock,
	// cue letters + memory markers, the ENGAGED loop band, stored-loop in/out
	// time chips, click-to-seek.
	// The engaged-loop band and the stored-loop chips are different things:
	// the chips come from hot-cue rows saved in rekordbox, the band is the
	// loop the engine is running right now. Only the chips existed until
	// DECKUX-04, so a live loop showed on the wavestack row and nowhere else.
	// No analysis -> explicit 'NO ANALYSIS' state; empty deck -> blank strip.
	// Never synthesized waveforms (COMPONENT-MAP 1.3).
	// Vocal blue bars (SPIKE-B1): 2px-ish top layer, drawn ONLY for real
	// PVDI regions (status 'rekordbox'); the two barless states surface as
	// explicit tooltips - three mandatory states, nothing invented.
	// Scrub-hover lyrics: hovering shows the word under the pointer above the strip.
	import { vocalsStatusTitle } from '$lib/components/rb/wave/vocals-title';
	import ScrubLyricStrip from '$lib/components/lyrics/ScrubLyricStrip.svelte';
	import { cancelHoverLoad, hoverLoadLyrics, lyricEntry } from '$lib/lyrics/lyrics-cache.svelte';
	import {
		indexLyricWords,
		nearSecondsForScale,
		resolvePointerWord,
		timeForPointer,
		type PointerWord,
		type WordIndex
	} from '$lib/lyrics/pointer-word';
	import { vocalsOf, type Vocals } from '$lib/rb/api-rb';
	import { playheadMs } from '$lib/rb/playhead-display.svelte';
	import { tracePlayhead } from '$lib/rb/playhead-trace';
	import { uiPrefs } from '$lib/rb/prefs.svelte';
	import { cueMarkerVisibility } from '$lib/rb/cue-marker-prefs';
	import { needleLockRefusal } from '$lib/rb/needle-lock';
	import { pushToast } from '$lib/stores.svelte';
	import { effectiveWaveformDesign, effectiveWavePalette, effectiveWaveScheme } from '$lib/rb/ui-skin';
	import { resolvePartnerStripBandColors, resolveStripBandColors } from '$lib/rb/wave-palette';
	import { partnerDecks } from '$lib/rb/link/partner-decks.svelte';
	import { paintBandGains } from '$lib/rb/wave-eq-gains.svelte';
	import { placeViewportBand, readWaveVisibleSpan, styleViewportBand } from '$lib/rb/wave-visible-span';
	import { keyAtPlayheadNow } from '$lib/player/key-playhead-lazy.svelte';
	import type { DeckState } from '$lib/rb/deck-state-types';
	import type { HotCueSlot } from '$lib/rb/hot-cue-types';
	import { drawStripWaveform, stripBackingSize, TEMPO_LANE_COLORS } from './strip-waveform-render';
	import { tempoCurveData, tempoStabilityKey, tempoStabilityTitle } from '$lib/rb/tempo-stability';
	import { requestTempoStability, tempoStabilityFor } from '$lib/rb/tempo-stability.svelte';
	import { readPalette } from '../wave/cues';
	import type { SectionSpan } from '../wave/sections';
	import { sectionsApiFor } from '../wave/sections-lazy.svelte';
	import { resolveDeckStripPreview } from '$lib/rb/deck-strip-preview';
	import { getAnlzEntry } from '$lib/components/rb/wave/anlz-cache.svelte';
	import { prefetchDeckStripAnlz } from './strip-anlz-prefetch';
	import { performanceCommandStatus } from '$lib/rb/performance-ipc.svelte';
	import { decodePreviewStrip } from '$lib/rb/api-rb';
	import { gridProviderChip } from './strip-grid-provider';
	import { phraseMomentTicks } from '$lib/rb/phrase-moment-ticks';
	import { snapFractionToPixels } from '$lib/ui/pixel-snap';
	import { SLIP_MARKER_ALPHA, slipStripX } from '../wave/slip-marker';
	import { effectiveQuantize } from '$lib/player/grid-features';
	import { overviewSeekMs, waveSnapModeFromModifiers } from '../wave/wave-scrub';
	import { devicePixelRatioNow, startDevicePixelRatioWatch } from '$lib/ui/device-pixel-ratio.svelte';

	let {
		deck,
		pending,
		onSeek,
		onPlay
	}: {
		deck: DeckState;
		pending: boolean;
		onSeek: (ms: number, pressT0Ms?: number) => Promise<void>;
		/** Q1: carries the originating click's own `event.timeStamp`. */
		onPlay: (pressT0Ms?: number, quantize?: boolean) => Promise<void>;
	} = $props();

	// Canvas backing resolution (CSS scales to 100% x var(--rb-strip-h)).

	let canvas: HTMLCanvasElement | undefined = $state();
	/** Play affordance above the last paused seek point (pct along strip). */
	let playHintPct: number | null = $state(null);

	const scrubOn: boolean = $derived(
		uiPrefs.lyrics_global && uiPrefs.lyrics_hover_scrub && deck.stable_id !== null
	);
	const wordIndex: WordIndex | null = $derived.by(() => {
		if (!scrubOn || deck.stable_id === null) return null;
		const entry = lyricEntry(deck.stable_id);
		if (entry === null || entry.state !== 'loaded' || entry.track === null) return null;
		if (entry.track.words.length === 0) return null;
		return indexLyricWords(entry.track.words);
	});

	let hoverX: number | null = $state(null);
	let stripW: number = $state(0);
	let pointer: PointerWord | null = $state(null);

	const overviewPositionMs: number = $derived(playheadMs(deck.deck_id, deck)); // ANIM-CLOCK-01 shared clock
	$effect(() => {
		if (deck.playing) tracePlayhead('overview', deck.deck_id, overviewPositionMs);
	});
	// Rendered strip width in CSS px, so the playhead can snap to the pixel grid.
	// Listen for density changes from mount, before the playhead below is ever read.
	startDevicePixelRatioWatch();
	let stripBoxW: number = $state(0);
	let stripBoxH: number = $state(0);
	// DECKUX-8337: draw at the strip's real device size; one repaint per resize.
	const backing = $derived(stripBackingSize(stripBoxW, stripBoxH, devicePixelRatioNow()));
	const W: number = $derived(backing.widthPx);
	const H: number = $derived(backing.heightPx);
	// Snapped to the device pixel grid (snapFractionToPixels), so the marker's
	// `left` is rewritten only when it moves, not every frame.
	const posPct: number = $derived(
		deck.duration_ms === null || deck.duration_ms === 0
			? 0
			: snapFractionToPixels(overviewPositionMs / deck.duration_ms, stripBoxW * devicePixelRatioNow()) * 100
	);
	// DECKUX-16910: the hidden SLIP head, a dimmed copy of the playhead moved by transform only
	// (device column back to CSS px); null, and so unmounted, the frame slip ends.
	const slipPx: number | null = $derived.by(() => {
		const dpr = devicePixelRatioNow();
		const x = slipStripX(deck, Math.round(stripBoxW * dpr));
		return x === null ? null : x / dpr;
	});

	// Validated vocals of the loaded analysis; null while no anlz payload.
	const vocals: Vocals | null = $derived(deck.anlz === null ? null : vocalsOf(deck.anlz));

	const vocalsTitle: string | null = $derived(vocalsStatusTitle(vocals));

	// Issue #8339: the daemon's tempo-stability read for the grid this deck
	// draws; the key moves with the grid, so an edit or a source flip refetches.
	const tempoKey: string | null = $derived(
		deck.stable_id === null || deck.anlz === null ? null : tempoStabilityKey(deck.stable_id, deck.anlz.beatgrid)
	);
	$effect(() => {
		if (tempoKey !== null && deck.stable_id !== null) requestTempoStability(deck.stable_id, tempoKey);
	});
	const tempoView = $derived(tempoKey === null ? null : tempoStabilityFor(tempoKey));
	const stripTitle: string | null = $derived(
		[vocalsTitle, tempoView === null ? null : tempoStabilityTitle(tempoView)].filter((t) => t !== null).join('\n') || null
	);

	const cueMarkers = $derived(cueMarkerVisibility(uiPrefs));
	const memoryCuesMs: number[] = $derived(
		!cueMarkers.memory || deck.anlz === null
			? []
			: deck.anlz.cues.filter((c) => c.kind === 'memory').map((c) => c.in_ms)
	);

	// DECKUX-LABEL-01: which producer served this deck's grid, as a small
	// neutral chip. PARITY-02's own-unavailable reason (rb_assets.py
	// _resolve_beatgrid_source) rides the chip's title, so an own-selected
	// track with no own analysis still says why the strip has no grid.
	const providerChip = $derived(gridProviderChip(deck.anlz));

	// First stored loop in the hot-cue bank -> in/out time chips (display-only
	// at v1 per COMPONENT-MAP 1.3; sparse coverage is real).
	const loopCue: { slot: HotCueSlot; in_ms: number; out_ms: number } | null = $derived.by(() => {
		for (const hc of deck.hot_cues) {
			if (hc.is_loop && hc.out_ms !== null) {
				return { slot: hc.slot, in_ms: hc.in_ms, out_ms: hc.out_ms };
			}
		}
		return null;
	});

	const loopCues: { in_ms: number; out_ms: number }[] = $derived(
		deck.hot_cues.flatMap((hc) => (hc.is_loop && hc.out_ms !== null ? [{ in_ms: hc.in_ms, out_ms: hc.out_ms }] : []))
	);

	// STRUCT-05: section bands (canvas) + labels (DOM) when show_sections is on.
	// Spans are memoized per phrases array, so this is not per-tick work. The
	// painter loads on first use (sections-lazy.svelte.ts); this re-derives
	// when it lands, so the bands appear without a reload.
	const sectionsApi = $derived(sectionsApiFor(uiPrefs.show_sections && deck.anlz !== null));
	const sectionSpansNow: readonly SectionSpan[] | null = $derived(
		sectionsApi !== null && deck.anlz !== null ? sectionsApi.sectionSpans(deck.anlz.phrases) : null
	);
	let wrapW: number = $state(0);
	const sectionLabels = $derived.by(() => {
		const dur = deck.duration_ms;
		if (sectionsApi === null || sectionSpansNow === null || dur === null || dur <= 0 || wrapW <= 0) return [];
		const minLabelPx = sectionsApi.SECTION_MIN_LABEL_PX;
		const served = deck.anlz?.phrases_source;
		const source = served === 'own' ? 'own sections' : served === 'own-fast' ? 'own fast sections' : 'rekordbox phrase';
		return sectionSpansNow.flatMap((span) => {
			const leftPct = ((span.start_s * 1000) / dur) * 100;
			const widthPct = (((span.end_s - span.start_s) * 1000) / dur) * 100;
			if ((widthPct / 100) * wrapW < minLabelPx) return [];
			const range = `${_fmtMmSs(span.start_s * 1000)}-${_fmtMmSs(span.end_s * 1000)}`;
			const ambient = span.ambient ? ' (ambient)' : '';
			return [{ span, leftPct, widthPct, title: `${span.label}${ambient}: ${range} (${source})` }];
		});
	});

	// STRUCT-07: drop and break moments as ticks, only while sections are shown:
	// gated on the same visible-spans state the bands draw from.
	const momentTicks = $derived(
		sectionSpansNow === null ? [] : phraseMomentTicks(deck.anlz?.phrase_moments, deck.duration_ms)
	);

	const keySegmentMarkersS: readonly number[] = $derived(
		keyAtPlayheadNow(deck.anlz, deck.position_ms, deck.key_shift_semitones, deck.key).markerTimesS
	);

	// ----------------------------------------------------------- _helpers

	function _pctOf(ms: number): number {
		if (deck.duration_ms === null || deck.duration_ms === 0) return 0;
		return (ms / deck.duration_ms) * 100;
	}

	function _fmtMmSs(ms: number): string {
		const totalS = Math.max(0, Math.floor(ms / 1000));
		const m = Math.floor(totalS / 60);
		const s = totalS % 60;
		return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
	}

	// Untracked warm-up: a tracked ensureAnlzPrefetch re-runs this effect on
	// its own LRU retouch forever (see strip-anlz-prefetch.ts).
	$effect(() => {
		prefetchDeckStripAnlz(deck.stable_id);
	});

	const stripPreview = $derived.by(() => {
		const sid = deck.stable_id;
		const entry = sid === null ? undefined : getAnlzEntry(sid);
		const cachedAnlz = entry !== undefined && entry.status === 'ready' ? entry.data : null;
		const listingPreview =
			entry !== undefined &&
			entry.status === 'ready' &&
			entry.data.local_waveform?.status === 'decoded'
				? decodePreviewStrip(
						entry.data.local_waveform.preview_b64,
						entry.data.local_waveform.preview_max
					)
				: null;
		return resolveDeckStripPreview({
			stableId: sid,
			deckAnlz: deck.anlz,
			cachedAnlz,
			listingPreview,
			deckPending: performanceCommandStatus.deck_pending[deck.deck_id] > 0,
			cacheLoading: entry !== undefined && entry.status === 'loading'
		});
	});

	// Every value read here is a tracked dependency, so the strip repaints
	// when the engaged loop changes - not only when the analysis arrives.
	$effect(() => {
		const c = canvas;
		if (c === undefined) return;
		const ctx = c.getContext('2d');
		if (ctx === null) throw new Error('StripWaveform: canvas 2d context unavailable');
		drawStripWaveform(ctx, {
			widthPx: W,
			heightPx: H,
			durationMs: deck.duration_ms,
			waveform: stripPreview.waveform,
			vocals,
			hideVocals: !uiPrefs.show_vocal_lane,
			loop: deck.loop,
			loopCues,
			sections:
				sectionsApi !== null && sectionSpansNow !== null && sectionSpansNow.length > 0
					? { spans: sectionSpansNow, palette: readPalette(c).sections, drawBands: sectionsApi.drawSectionBands }
					: null,
			waveformDesign: effectiveWaveformDesign(uiPrefs.waveform_design, uiPrefs.ui_skin),
			// B2BBOOTH-16134c: the other DJ's track draws in the partner bands.
			bandColors:
				partnerDecks[deck.deck_id] !== null
					? resolvePartnerStripBandColors(effectiveWaveScheme(uiPrefs.theme, uiPrefs.ui_skin))
					: resolveStripBandColors(effectiveWaveScheme(uiPrefs.theme, uiPrefs.ui_skin), effectiveWavePalette(uiPrefs.wave_palette, uiPrefs.ui_skin)),
			bandGains: paintBandGains(deck.deck_id, uiPrefs.wave_eq_reflect),
			tempo: uiPrefs.show_tempo_lane ? tempoCurveData(tempoView) : null,
			tempoColors: TEMPO_LANE_COLORS[effectiveWaveScheme(uiPrefs.theme, uiPrefs.ui_skin)],
			tempoScale: uiPrefs.tempo_lane_scale,
			// CSS stretches the backing store; icons are drawn narrower by this much.
			// stripBoxW is bound state, so this repaints once layout has measured the
			// strip (a read of c.clientWidth alone ran before layout and stayed at 0).
			tempoXStretch: stripBoxW > 0 && c.clientHeight > 0 ? (stripBoxW / W) / (c.clientHeight / H) : 1,
			cueMarkers
		});
	});

	$effect(() => {
		if (deck.playing || deck.stable_id === null) playHintPct = null;
	});

	// WAVEZOOM-16449: the zoomed row's on-screen span, moved per frame on its
	// own layer so the strip canvas is never repainted for it.
	let viewportBand: HTMLSpanElement | undefined = $state();
	$effect(() => {
		const el = viewportBand;
		if (el === undefined) return;
		styleViewportBand(el);
		const id = deck.deck_id;
		let raf = 0;
		const tick = (): void => {
			placeViewportBand(el, readWaveVisibleSpan(id), deck.duration_ms);
			raf = requestAnimationFrame(tick);
		};
		raf = requestAnimationFrame(tick);
		return () => cancelAnimationFrame(raf);
	});

	function _pointAt(e: MouseEvent): { x: number; t: number } | null {
		if (deck.duration_ms === null || deck.duration_ms === 0) return null;
		const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
		if (rect.width <= 0) return null;
		stripW = rect.width;
		const x = Math.min(rect.width, Math.max(0, e.clientX - rect.left));
		return { x, t: timeForPointer(x, rect.width, deck.duration_ms / 1000) };
	}

	function _resolveAt(t: number): PointerWord | null {
		if (wordIndex === null || deck.duration_ms === null || stripW <= 0) return null;
		return resolvePointerWord(wordIndex, t, {
			nearS: nearSecondsForScale(deck.duration_ms / 1000 / stripW)
		});
	}

	function handleStripPointerMove(e: PointerEvent): void {
		const point = _pointAt(e);
		if (point === null) return;
		hoverX = point.x;
		if (scrubOn && deck.stable_id !== null && uiPrefs.lyrics_load_strategy === 'hover') {
			hoverLoadLyrics(deck.stable_id);
		}
		pointer = _resolveAt(point.t);
	}

	function handleStripPointerLeave(): void {
		hoverX = null;
		pointer = null;
		if (deck.stable_id !== null) cancelHoverLoad(deck.stable_id);
	}

	async function handleClick(e: MouseEvent): Promise<void> {
		if (deck.duration_ms === null) return;
		// DECKCTL-10421: Needle Lock keeps a stray touch from seeking a playing deck.
		const lockHint = needleLockRefusal(uiPrefs.deck_needle_lock, deck.playing);
		if (lockHint !== null) {
			pushToast(lockHint, 'info');
			return;
		}
		const el = e.currentTarget as HTMLElement;
		const rect = el.getBoundingClientRect();
		const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));
		const state = _resolveAt(timeForPointer(ratio * rect.width, rect.width, deck.duration_ms / 1000));
		if (
			state !== null &&
			state.kind === 'inside' &&
			state.focusStartS !== null
		) {
			await onSeek(state.focusStartS * 1000, e.timeStamp);
			if (!deck.playing) playHintPct = (state.focusStartS * 1000 / deck.duration_ms) * 100;
			return;
		}
		// WAVE-SEEK-01: proportional to the whole track; quantize on snaps to the
		// NEAREST beat of the engine's own grid, never a bar or phrase.
		const targetMs = overviewSeekMs({
			pointerX: e.clientX - rect.left,
			widthPx: rect.width,
			durationMs: deck.duration_ms,
			beats: deck.anlz?.beatgrid.beats ?? null,
			mode: waveSnapModeFromModifiers(e, effectiveQuantize(deck))
		});
		await onSeek(targetMs, e.timeStamp);
		if (!deck.playing) playHintPct = (targetMs / deck.duration_ms) * 100;
	}

	async function handlePlayHint(e: MouseEvent): Promise<void> {
		e.stopPropagation();
		playHintPct = null;
		await onPlay(e.timeStamp, e.metaKey || e.ctrlKey);
	}
</script>

<div class="strip-wrap" bind:clientWidth={wrapW}>
	{#if playHintPct !== null && !deck.playing && deck.stable_id !== null}
		<button
			type="button"
			class="play-hint"
			style={`left:${playHintPct}%`}
			aria-label={`play from waveform deck ${deck.deck_id}`}
			data-testid={`waveform-play-deck-${deck.deck_id}`}
			title="Play"
			onclick={(e) => void handlePlayHint(e)}
		>
			▶
		</button>
	{/if}
	<button
		class="strip"
		onclick={(e) => void handleClick(e)}
		onpointermove={handleStripPointerMove}
		onpointerleave={handleStripPointerLeave}
		disabled={deck.stable_id === null || pending}
		aria-label={`waveform seek deck ${deck.deck_id}`}
		data-testid={`waveform-seek-deck-${deck.deck_id}`} data-wave-surface="strip"
		title={stripTitle ?? undefined}
		bind:clientWidth={stripBoxW}
		bind:clientHeight={stripBoxH}
	>
		<canvas bind:this={canvas} width={W} height={H}></canvas>
		<span class="viewport-band" bind:this={viewportBand} data-testid={`strip-viewport-band-${deck.deck_id}`} aria-hidden="true" style="display: none"></span>

		{#if stripPreview.loading}
			<span class="strip-loading" aria-busy="true" title="Loading waveform preview">…</span>
		{:else if deck.anlz_error !== null}
			<span class="no-anlz" title="No rekordbox ANLZ for this track - the strip has no waveform, beatgrid, or cue overlay">NO ANALYSIS</span>
		{:else if providerChip !== null}
			<span class="grid-provider" data-testid={`grid-provider-chip-${deck.deck_id}`} title={providerChip.title}>{providerChip.text}</span>
		{/if}

		{#each sectionLabels as item, i (i)}
			<span
				class="section-label"
				data-testid={`deck-section-label-${deck.deck_id}`}
				data-section-family={item.span.family}
				style={`left:${item.leftPct}%;max-width:${item.widthPct}%`}
				title={item.title}
			>{item.span.label}</span>
		{/each}

		{#each momentTicks as tick, i (i)}
			<span
				class="moment-tick"
				data-testid={`deck-moment-tick-${deck.deck_id}`}
				data-moment-kind={tick.kind}
				style={`left:${tick.leftPct}%`}
				title={tick.title}
			>{tick.text}</span>
		{/each}

		{#each memoryCuesMs as ms, i (i)}
			<span class="mem-cue" style={`left:${_pctOf(ms)}%`}></span>
		{/each}

		{#each keySegmentMarkersS as atS, i (i)}
			<span
				class="key-seg-marker"
				style={`left:${_pctOf(atS * 1000)}%`}
				title={`key change at ${_fmtMmSs(atS * 1000)}`}
			></span>
		{/each}

		{#each deck.hot_cues as hc (hc.slot)}
			{#if !(hc.is_loop && hc.out_ms !== null) && cueMarkers.hot}
				<span class="cue-letter" data-testid={`deck-cue-letter-${deck.deck_id}`} data-cue-slot={hc.slot} style={`left:${_pctOf(hc.in_ms)}%`}>{hc.slot}</span>
			{/if}
		{/each}

		{#if loopCue !== null && cueMarkers.loop}
			<span class="loop-chip in" style={`left:${_pctOf(loopCue.in_ms)}%`} title={`Loop in at ${_fmtMmSs(loopCue.in_ms)} (hot cue ${loopCue.slot})`}>
				{loopCue.slot} {_fmtMmSs(loopCue.in_ms)}
			</span>
			<span class="loop-chip out" style={`left:${_pctOf(loopCue.out_ms)}%`} title={`Loop out at ${_fmtMmSs(loopCue.out_ms)}`}>
				{_fmtMmSs(loopCue.out_ms)}
			</span>
		{/if}

		{#if deck.stable_id !== null}
			<span class="played" style={`width:${posPct}%`} aria-hidden="true"></span>
			<span class="pos" style={`left:${posPct}%`}></span>
			{#if slipPx !== null}
				<span
					class="pos slip"
					data-testid={`slip-marker-strip-deck-${deck.deck_id}`}
					style={`transform:translateX(${slipPx}px);opacity:${SLIP_MARKER_ALPHA}`}
					aria-hidden="true"
				></span>
			{/if}
		{/if}
	</button>

	{#if wordIndex !== null && pointer !== null && hoverX !== null && stripW > 0}
		<ScrubLyricStrip index={wordIndex} state={pointer} xPx={hoverX} widthPx={stripW} />
	{/if}
</div>

<style>
	.strip-wrap {
		position: relative;
		width: 100%;
		flex: 0 0 auto;
		overflow: visible;
		z-index: 2;
	}
	.play-hint {
		position: absolute;
		bottom: calc(100% + 2px);
		transform: translateX(-50%);
		z-index: 5;
		width: 22px;
		height: 22px;
		padding: 0;
		border: 1px solid rgba(236, 240, 244, 0.65);
		border-radius: 50%;
		background: color-mix(in srgb, var(--rb-panel-raised) 70%, #000);
		color: #fff;
		font-size: 11px;
		line-height: 1;
		cursor: pointer;
		box-shadow: 0 2px 8px rgba(0, 0, 0, 0.45);
	}
	.play-hint:hover {
		background: var(--rb-accent);
		border-color: var(--rb-accent);
		color: var(--rb-on-accent, #fff);
	}
	.strip {
		position: relative;
		display: block;
		width: 100%;
		height: var(--rb-strip-h);
		min-height: var(--rb-strip-h);
		padding: 0;
		margin: 0;
		background: var(--rb-well, #080a0d);
		border: 1px solid var(--rb-border);
		cursor: pointer;
		overflow: hidden;
	}
	.strip:disabled {
		cursor: default;
	}
	canvas {
		display: block;
		width: 100%;
		height: 100%;
	}
	.no-anlz {
		position: absolute;
		inset: 0;
		display: flex;
		align-items: center;
		justify-content: center;
		font-size: var(--rb-fs-label);
		color: var(--rb-text-dim);
		letter-spacing: 1px;
	}
	/* DECKUX-LABEL-01: a provider fact, not a warning - small, dim, cornered. */
	.grid-provider {
		position: absolute;
		top: 1px;
		right: 4px;
		font-size: var(--rb-fs-label);
		color: var(--rb-text-dim);
		opacity: 0.8;
		pointer-events: none;
		white-space: nowrap;
	}
	.section-label {
		position: absolute;
		bottom: 0;
		padding: 0 2px 0 3px;
		overflow: hidden;
		white-space: nowrap;
		text-overflow: clip;
		font-size: 8px;
		line-height: 9px;
		font-weight: 600;
		color: var(--rb-text);
		text-shadow: 0 0 2px var(--rb-bg);
		pointer-events: none;
		box-sizing: border-box;
	}
	.moment-tick {
		position: absolute;
		top: 0;
		padding-left: 2px;
		border-left: 1px solid var(--rb-text);
		font-size: 8px;
		line-height: 9px;
		font-weight: 700;
		color: var(--rb-text);
		text-shadow: 0 0 2px var(--rb-bg);
		pointer-events: auto;
		white-space: nowrap;
	}
	.moment-tick[data-moment-kind='break'] {
		font-weight: 400;
		opacity: 0.8;
	}
	.mem-cue {
		position: absolute;
		top: 0;
		width: 0;
		height: 0;
		margin-left: -3px;
		border-left: 3px solid transparent;
		border-right: 3px solid transparent;
		border-top: 4px solid var(--rb-red);
	}
	.key-seg-marker {
		position: absolute;
		top: 0;
		bottom: 0;
		width: 1px;
		margin-left: -1px;
		background: rgba(230, 180, 60, 0.85);
	}
	.cue-letter {
		position: absolute;
		top: 0;
		margin-left: -1px;
		padding: 0 1px;
		font-size: 8px;
		line-height: 9px;
		color: var(--rb-bg);
		background: var(--rb-green);
		border-radius: 1px;
	}
	.loop-chip {
		position: absolute;
		bottom: 0;
		margin-left: 1px;
		padding: 0 2px;
		font-size: 8px;
		line-height: 10px;
		font-variant-numeric: tabular-nums;
		border-radius: 1px;
		white-space: nowrap;
	}
	.loop-chip.in {
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
	}
	.loop-chip.out {
		background: var(--rb-green);
		color: #04120a;
	}
	/* Already-played song: waveform, vocal bars, and cue chips sit under this. */
	.played {
		position: absolute;
		left: 0;
		top: 0;
		bottom: 0;
		z-index: 2;
		background: rgba(0, 0, 0, 0.55);
		pointer-events: none;
	}
	/* 1px on purpose. Red reads on the dark strip without a wider stroke. */
	.pos {
		position: absolute;
		top: 0;
		bottom: 0;
		z-index: 3;
		width: 1px;
		/* DECKGAP-7691e: red on Default and Gothic; a light skin keeps its own dark hook. */
		background: var(--rb-strip-pos, #ff2d2d);
		box-shadow: 0 0 3px var(--rb-strip-pos-glow, rgba(255, 45, 45, 0.95));
		pointer-events: none;
	}
	.pos.slip {
		left: 0;
	}
</style>
