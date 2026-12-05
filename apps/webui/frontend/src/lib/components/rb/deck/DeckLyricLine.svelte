<script lang="ts">
	/**
	 * Deck one-line lyric readout - the compact strip that lives in the slack
	 * BELOW the hot-cue bank. Derived from the af--karaoke-ui-deck spike's
	 * LyricsPanel, trimmed to what fits a deck: the current line (word wipe
	 * when the server band allows it) plus, when `rows` is 2, the inbound
	 * line underneath.
	 *
	 * THE CLOCK CONTRACT
	 *  - word timings are immutable SOURCE-TRACK seconds;
	 *  - `positionSource()` must return the source position of the sample the
	 *    output has ACTUALLY PRESENTED (the engine presented clock,
	 *    DeckState.position_ms). Never wall time. Seeks and rate changes need
	 *    no special case: the next frame simply reads a different position;
	 *  - half-open [start_s, end_s) picks the active word, and the inter-word
	 *    gap is a REAL state with NO active word.
	 *
	 * TICK DISCIPLINE (from the spike's Deck mount): reactive piggyback. The
	 * engine writes DeckState.position_ms on ITS OWN rAF; reading it through
	 * `positionSource()` inside the $effect IS the subscription, so this
	 * component runs exactly once per engine frame and never starts a second
	 * loop. Per frame it writes exactly TWO custom properties on ONE node
	 * (--kar-word-fill, --kar-line-prog); everything else is $state, so a
	 * steady word costs zero DOM work.
	 *
	 * PER-LINE TRUST comes from the server's calibrated witness band, mapped
	 * in build-track.ts: good = word wipe, uncertain = whole-line dimmed,
	 * bad = whole-line amber (never animate confidently over words the
	 * witness distrusts), unjudged = whole-line neutral.
	 */
	import { buildWordLineMap, lineAtOrNull, resolveCursor } from '$lib/rb/lyrics/cursor';
	import type { LyricsCursor } from '$lib/rb/lyrics/cursor';
	import {
		deckLyricPageIndex,
		fitDeckLyricLine,
		type DeckLyricFit
	} from '$lib/rb/lyrics/deck-lyric-fit';
	import type { LyricsPlaybackState, LyricsTrack } from '$lib/rb/lyrics/types';

	let {
		track,
		entryState,
		error = null,
		positionSource,
		rows
	}: {
		track: LyricsTrack | null;
		/** lyrics-cache state for this deck's track (honest, never mocked). */
		entryState: 'loading' | 'loaded' | 'none' | 'error';
		/** Fetch or adapter failure, rendered as a real failure. */
		error?: string | null;
		positionSource: () => number | null;
		/** 1 = current line only; 2-3 = current plus upcoming preview lines. */
		rows: 1 | 2 | 3;
	} = $props();

	// Per-track derived structure, rebuilt only when the track changes.
	const wordLine: Int32Array | null = $derived(track === null ? null : buildWordLineMap(track));

	// ------------------------------------------------------------ live state
	// Assigning an unchanged primitive is a no-op in Svelte 5, so a steady
	// word costs zero DOM work.
	let lineIndex: number | null = $state(null);
	let wordIndex: number | null = $state(null);
	let nextLineIndex: number | null = $state(null);
	let playState: LyricsPlaybackState = $state('preroll');
	/** Highest word index already finished. Survives inter-word gaps, so a
	 *  50ms gap mid-line does not blank the words already sung. */
	let sungThrough: number = $state(-1);
	/** Countdown quantised to 0.1s so the text node changes 10x/s, not 60x/s. */
	let countdownTenths: number | null = $state(null);

	/** Share of the current line already played, quantised to 1/16 so a
	 *  paged long line re-renders a handful of times per line, not per frame. */
	let lineSixteenths: number = $state(0);

	let rootEl: HTMLDivElement | null = $state(null);
	let measureEl: HTMLDivElement | null = $state(null);
	let boxWidthPx = $state(0);
	let boxHeightPx = $state(0);
	let hint = 0;

	// The column's real box: the fit below re-runs only when it changes.
	$effect(() => {
		const el = rootEl;
		if (el === null || typeof ResizeObserver === 'undefined') return;
		const ro = new ResizeObserver((entries) => {
			for (const entry of entries) {
				boxWidthPx = entry.contentRect.width;
				boxHeightPx = entry.contentRect.height;
			}
		});
		ro.observe(el);
		return () => ro.disconnect();
	});

	function tickAt(t: number | null): void {
		if (track === null || wordLine === null) return;
		if (t === null || !Number.isFinite(t)) return;

		const cursor: LyricsCursor = resolveCursor(track, wordLine, t, hint);
		hint = cursor.hint;

		// Two custom properties on one node. This is the whole per-frame cost.
		if (rootEl !== null) {
			rootEl.style.setProperty('--kar-word-fill', String(cursor.wordProgress ?? 0));
			rootEl.style.setProperty('--kar-line-prog', String(cursor.lineProgress));
		}

		playState = cursor.state;
		lineIndex = cursor.lineIndex;
		wordIndex = cursor.wordIndex;
		nextLineIndex = cursor.nextLineIndex;
		lineSixteenths = Math.floor(cursor.lineProgress * 16);
		countdownTenths =
			cursor.nextVocalInMs === null ? null : Math.max(0, Math.round(cursor.nextVocalInMs / 100));
		sungThrough =
			cursor.wordIndex !== null
				? cursor.wordIndex - 1
				: cursor.state === 'preroll'
					? -1
					: cursor.hint;
	}

	/** Reactive drive: reading the engine's presented clock subscribes this
	 * effect to the engine's own rAF. `tickAt` writes only state this effect
	 * never reads back, so it cannot re-trigger itself. */
	$effect(() => {
		tickAt(positionSource());
	});

	// A track switch keeps the OLD cursor for a frame, so every index below
	// may point past the new track's lines. lineAtOrNull answers null, never
	// undefined, and the reset clears the stale cursor before the next render.
	$effect.pre(() => {
		void track;
		lineIndex = null;
		wordIndex = null;
		nextLineIndex = null;
		sungThrough = -1;
		lineSixteenths = 0;
		playState = 'preroll';
		hint = 0;
	});

	const currentLine = $derived(lineAtOrNull(track, lineIndex));
	const nextLine = $derived(lineAtOrNull(track, nextLineIndex));
	const thirdLine = $derived(lineAtOrNull(track, nextLineIndex === null ? null : nextLineIndex + 1));
	/** Words of the current line, rebuilt only on a line change. */
	const lineWords = $derived(
		track === null || currentLine === null
			? []
			: track.words
					.slice(currentLine.first_word, currentLine.last_word + 1)
					.map((w, i) => ({ index: currentLine.first_word + i, text: w.word }))
	);

	// ------------------------------------------------------------ line fit
	// LYR-10 (bug B3): the current line wraps, shrinks, takes the preview
	// rows' height and, only as a last resort, pages - it never loses words.
	const BASE_FONT_PX = $derived(rows === 1 ? 11.5 : 12.5);
	const FLOOR_FONT_PX = 9;
	const PREVIEW_ROW_PX = 12;
	const isWordLine = $derived(currentLine !== null && currentLine.fidelity === 'word');
	const approxPrefix = $derived(
		currentLine !== null && !isWordLine && currentLine.band !== 'unjudged' ? '~ ' : ''
	);
	/** The tokens the fit and the pager work on: real word spans in word
	 *  mode, the whole-line text split on whitespace otherwise. */
	const fitWords: string[] = $derived(
		currentLine === null
			? []
			: isWordLine
				? lineWords.map((w) => w.text)
				: currentLine.text.split(/\s+/).filter((w) => w.length > 0)
	);

	function measureLyricText(text: string, fontPx: number): number {
		const el = measureEl;
		if (el === null) return 0;
		el.style.fontSize = `${fontPx}px`;
		el.style.lineHeight = '1.3';
		el.textContent = approxPrefix + text;
		if (el.scrollWidth > el.clientWidth + 0.5) return Number.POSITIVE_INFINITY;
		return el.scrollHeight;
	}

	const lineFit: DeckLyricFit = $derived.by(() => {
		// Read the box so a resize re-fits; the measurer reads its width.
		void boxWidthPx;
		if (measureEl === null || boxWidthPx <= 0) {
			return { fontPx: BASE_FONT_PX, previews: rows - 1, pageStarts: [0] };
		}
		return fitDeckLyricLine(
			fitWords,
			{
				baseFontPx: BASE_FONT_PX,
				floorFontPx: FLOOR_FONT_PX,
				stepPx: 0.5,
				maxPreviews: rows - 1,
				previewRowPx: PREVIEW_ROW_PX,
				boxHeightPx
			},
			measureLyricText
		);
	});
	const pageIndex = $derived(
		deckLyricPageIndex(
			lineFit.pageStarts,
			isWordLine && currentLine !== null && wordIndex !== null
				? wordIndex - currentLine.first_word
				: null,
			lineSixteenths / 16
		)
	);
	const pageStart = $derived(lineFit.pageStarts[pageIndex] ?? 0);
	const pageEnd = $derived(lineFit.pageStarts[pageIndex + 1] ?? fitWords.length);
	const pageWords = $derived(lineWords.slice(pageStart, pageEnd));
	const pageText = $derived(
		lineFit.pageStarts.length > 1 ? fitWords.slice(pageStart, pageEnd).join(' ') : (currentLine?.text ?? '')
	);
	const pageTip = $derived(
		lineFit.pageStarts.length > 1
			? ` Long line shown in ${lineFit.pageStarts.length} parts (${pageIndex + 1} of ${lineFit.pageStarts.length}) so no word is cut.`
			: ''
	);

	// ------------------------------------------------------------- titles
	const countdownTip =
		'seconds of source-track time until the next sung word starts, from the presented clock';
	const bandTip = $derived.by(() => {
		if (currentLine === null) return '';
		const judged =
			currentLine.n_judged === 0
				? 'the ASR witness judged none of its words'
				: `${currentLine.n_red} of ${currentLine.n_judged} witness-judged words are in ` +
					`the red classes` +
					(currentLine.quality === null
						? ''
						: ` (${Math.round(currentLine.quality * 100)}% clean)`);
		if (currentLine.band === 'good') {
			return `witness band GOOD: per-word wipe follows the aligner onsets. ${judged}.`;
		}
		if (currentLine.band === 'uncertain') {
			return (
				`witness band UNCERTAIN: the whole line lights on entry, dimmed - word onsets ` +
				`are not trusted enough to point at a syllable. ${judged}.`
			);
		}
		if (currentLine.band === 'bad') {
			return (
				`witness band BAD: the ASR witness contradicts this line's alignment, so it ` +
				`lights whole and never animates per word. ${judged}.`
			);
		}
		return (
			`witness band UNJUDGED: the whole line lights on entry; the witness has not ` +
			`judged these words, so per-word timing is neither claimed nor denied.`
		);
	});
	const trackTip = $derived(
		track === null
			? ''
			: `deck lyric line - bands across ${track.lines.length} lines: ` +
				`${track.band_counts.good} good / ${track.band_counts.uncertain} uncertain / ` +
				`${track.band_counts.bad} bad / ${track.band_counts.unjudged} unjudged; ` +
				`${track.word_fidelity_lines} animate per word (calibrated witness bands, ` +
				`served by the API)`
	);

	function countdownText(tenths: number): string {
		return `${(tenths / 10).toFixed(1)}s`;
	}
</script>

<div
	class="dkl"
	class:dkl-compact={rows === 1}
	data-deck-lyric-state={entryState}
	data-state={playState}
	data-band={currentLine?.band ?? ''}
	bind:this={rootEl}
	title={trackTip}
>
	{#if error !== null}
		<div class="dkl-row dkl-msg" title={`lyrics unavailable: ${error}`}>
			<span class="dkl-tag dkl-tag-err">LYRICS ERR</span>
			<span class="dkl-dim">{error}</span>
		</div>
	{:else if entryState === 'loading'}
		<div class="dkl-row dkl-msg" title="lyric word payload is loading from the daemon">
			<span class="dkl-dim">lyrics&hellip;</span>
		</div>
	{:else if entryState === 'none'}
		<div
			class="dkl-row dkl-msg"
			title="the lyrics pipeline has no data for this track yet - see the /lyrics API"
		>
			<span class="dkl-tag">NO LYRIC DATA</span>
		</div>
	{:else if track === null}
		<!-- entryState 'loaded' but no adapted track and no error: unreachable
		     by construction in Deck.svelte; render honestly anyway. -->
		<div class="dkl-row dkl-msg" title="lyric entry loaded but no track was adapted">
			<span class="dkl-tag dkl-tag-err">LYRICS ERR</span>
			<span class="dkl-dim">empty adapted track</span>
		</div>
	{:else if track.verdict === 'no-lyrics'}
		<div
			class="dkl-row dkl-msg"
			title="calibrated verdict: no lyrics (stem vocal coverage below the pinned threshold in apps/lyrics/vocal_presence.py). Words exist in the payload but are not trusted for display."
		>
			<span class="dkl-tag">NO LYRICS</span>
			<span class="dkl-dim">instrumental verdict</span>
		</div>
	{:else}
		<div class="dkl-cur">
			{#if playState === 'preroll' || playState === 'gap'}
				<div class="dkl-row dkl-current dkl-gap">
					<span class="dkl-cd-label">VOCAL IN</span>
					<span class="dkl-cd-value" title={countdownTip}>
						{countdownTenths === null ? '--' : countdownText(countdownTenths)}
					</span>
				</div>
			{:else if playState === 'outro'}
				<div class="dkl-row dkl-current dkl-gap">
					<span class="dkl-cd-label dkl-cd-done" title="the last sung word of this track has ended"
						>VOCAL DONE</span
					>
				</div>
			{:else if currentLine !== null && isWordLine}
				{#key `${lineIndex}:${pageIndex}`}
					<div
						class="dkl-row dkl-current dkl-fit"
						class:dkl-paged={lineFit.pageStarts.length > 1}
						style:font-size={`${lineFit.fontPx}px`}
						data-lyric-pages={lineFit.pageStarts.length}
						title={bandTip + pageTip}
					>
						{#each pageWords as word (word.index)}<span
								class="dkl-word"
								class:dkl-sung={word.index <= sungThrough}
								class:dkl-live={word.index === wordIndex}
								data-word={word.text}>{word.text}</span
							>{' '}{/each}
					</div>
				{/key}
			{:else if currentLine !== null}
				{#key `${lineIndex}:${pageIndex}`}
					<div
						class="dkl-row dkl-current dkl-fit dkl-whole"
						class:dkl-paged={lineFit.pageStarts.length > 1}
						class:dkl-uncertain={currentLine.band === 'uncertain'}
						class:dkl-bad={currentLine.band === 'bad'}
						style:font-size={`${lineFit.fontPx}px`}
						data-lyric-pages={lineFit.pageStarts.length}
						title={bandTip + pageTip}
					>
						{#if currentLine.band !== 'unjudged'}<span
								class="dkl-approx"
								title="approximate timing: this line does not carry trusted per-word onsets"
								>~</span
							>{/if}{pageText}
					</div>
				{/key}
			{/if}
		</div>

		{#if rows >= 2 && lineFit.previews >= 1}
			<div class="dkl-row dkl-next" title="the line coming up next">
				{#if nextLine !== null}<span class="dkl-next-mark">&gt;</span>{nextLine.text}{/if}
			</div>
		{/if}
		{#if rows === 3 && lineFit.previews >= 2}
			<div class="dkl-row dkl-next dkl-next2" title="the line after next">
				{#if thirdLine !== null}<span class="dkl-next-mark">&gt;&gt;</span>{thirdLine.text}{/if}
			</div>
		{/if}
	{/if}
	<!-- Off-screen twin of the current line, used only to measure the fit. -->
	<div class="dkl-fit dkl-measure" aria-hidden="true" bind:this={measureEl}></div>
</div>

<style>
	/* LYR-17204: the live (being-sung) word was hard-coded white, which
	   vanished on the Light skin's pale deck. Light uses its own text colour. */
	:global(html[data-skin='light']) .dkl {
		--dkl-live: var(--rb-text, #15181c);
	}
	.dkl {
		--kar-word-fill: 0;
		--kar-line-prog: 0;
		--dkl-dim: var(--rb-text-dim, #7a8088);
		--dkl-sung: color-mix(in srgb, var(--rb-accent, #2f6fd6) 45%, var(--rb-text, #c8cdd2));
		--dkl-live: #ffffff;

		display: flex;
		flex-direction: column;
		justify-content: center;
		gap: 0;
		/* Fill the host column (Deck.svelte .deck-lyric-host) so the fit
		 * measures the real box, not a shrink-wrapped one. */
		flex: 1 1 auto;
		align-self: stretch;
		position: relative;
		min-width: 0;
		min-height: 0;
		overflow: hidden;
		font-family: var(--rb-font);
	}
	.dkl-row {
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		min-width: 0;
		flex: 0 0 auto;
	}
	.dkl-current {
		height: 18px;
		line-height: 18px;
		font-size: 12.5px;
		font-weight: 600;
		letter-spacing: -0.01em;
		color: var(--dkl-dim);
		animation: dkl-line-in 130ms ease-out;
	}
	/* Compact one-row mode: the canonical 4-deck layout leaves only 15px of
	 * slack below the cue bank, so the single row must fit 14px. */
	.dkl-compact .dkl-current {
		height: 14px;
		line-height: 14px;
		font-size: 11.5px;
	}
	/* LYR-10 (bug B3): the sung line takes the column's free height and
	 * WRAPS instead of ellipsizing; its size comes from deck-lyric-fit.ts via
	 * an inline font-size. The preview rows stay pinned at the bottom, so a
	 * wrapped line never pushes them around. */
	.dkl-cur {
		flex: 1 1 0;
		min-height: 0;
		display: flex;
		flex-direction: column;
		justify-content: center;
		overflow: hidden;
	}
	.dkl-fit,
	.dkl-compact .dkl-fit {
		height: auto;
		line-height: 1.3;
		font-weight: 600;
		letter-spacing: -0.01em;
		white-space: normal;
		overflow-wrap: anywhere;
		text-overflow: clip;
		flex: 0 0 auto;
	}
	/* Its measuring twin: same type, same width, never painted. A word wider
	 * than the column must not wrap here, so the fit sees it and shrinks. */
	.dkl-measure {
		position: absolute;
		left: 0;
		top: 0;
		width: 100%;
		visibility: hidden;
		pointer-events: none;
		overflow: hidden;
		line-height: 1.3;
		overflow-wrap: anywhere;
	}
	.dkl-compact .dkl-msg {
		height: 14px;
		line-height: 14px;
	}
	.dkl-compact .dkl-cd-value {
		font-size: 11px;
	}
	.dkl-next {
		height: 12px;
		line-height: 12px;
		font-size: 10px;
		color: color-mix(in srgb, var(--dkl-dim) 85%, transparent);
	}
	.dkl-next-mark {
		color: var(--rb-accent, #2f6fd6);
		font-weight: 700;
		margin-right: 3px;
	}

	/* ------------------------------------------------------- word wipe */
	.dkl-word {
		position: relative;
		color: var(--dkl-dim);
		white-space: pre;
	}
	.dkl-sung {
		color: var(--dkl-sung);
	}
	.dkl-live {
		color: color-mix(in srgb, var(--dkl-sung) 45%, var(--dkl-dim));
	}
	/* The karaoke wipe: an overlaid copy of the same glyphs, clipped to the
	   word's own [start,end) progress. Driven by --kar-word-fill, which is
	   (with --kar-line-prog) the only thing written per frame. */
	.dkl-live::after {
		content: attr(data-word);
		position: absolute;
		left: 0;
		top: 0;
		width: calc(var(--kar-word-fill) * 100%);
		overflow: hidden;
		color: var(--dkl-live);
		text-shadow: 0 0 8px var(--rb-accent-glow, rgba(47, 111, 214, 0.55));
		white-space: pre;
		pointer-events: none;
	}

	/* ------------------------------------------ whole-line (non-good bands) */
	.dkl-whole {
		color: var(--dkl-live);
		animation: dkl-line-flare 220ms ease-out;
	}
	.dkl-whole.dkl-uncertain {
		color: color-mix(in srgb, var(--dkl-live) 55%, var(--dkl-dim));
	}
	.dkl-whole.dkl-bad {
		color: var(--rb-orange, #e8a13a);
	}
	.dkl-approx {
		color: var(--rb-orange, #e8a13a);
		margin-right: 4px;
		opacity: 0.85;
	}

	/* --------------------------------------------------- gap / countdown */
	.dkl-gap {
		display: flex;
		align-items: baseline;
		gap: 5px;
	}
	.dkl-cd-label {
		font-size: 9px;
		font-weight: 700;
		letter-spacing: 0.08em;
		color: var(--dkl-dim);
	}
	.dkl-cd-done {
		color: color-mix(in srgb, var(--dkl-dim) 70%, transparent);
	}
	.dkl-cd-value {
		font-size: 12px;
		font-weight: 700;
		font-variant-numeric: tabular-nums;
		color: var(--rb-accent, #2f6fd6);
		cursor: help;
	}

	/* -------------------------------------------------- honest messages */
	.dkl-msg {
		display: flex;
		align-items: center;
		gap: 5px;
		height: 18px;
		line-height: 18px;
		cursor: help;
	}
	.dkl-tag {
		font-size: 9px;
		font-weight: 700;
		letter-spacing: 0.06em;
		color: var(--dkl-dim);
	}
	.dkl-tag-err {
		color: var(--rb-orange, #e8a13a);
	}
	.dkl-dim {
		font-size: 10px;
		color: var(--dkl-dim);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	@keyframes dkl-line-in {
		from {
			opacity: 0.25;
			transform: translateY(3px);
		}
		to {
			opacity: 1;
			transform: translateY(0);
		}
	}
	@keyframes dkl-line-flare {
		from {
			opacity: 0.3;
			transform: translateY(3px);
		}
		60% {
			opacity: 1;
		}
		to {
			opacity: 1;
			transform: translateY(0);
		}
	}

	/* A11Y-11811: reduced motion (OS or Appearance); mirrors app.css. */
	@media (prefers-reduced-motion: reduce) {
		:where(*) {
			animation-duration: 0.01ms;
			animation-iteration-count: 1;
			transition-duration: 0.01ms;
		}
	}
	:global(html[data-reduce-motion]) :where(*) {
		animation-duration: 0.01ms;
		animation-iteration-count: 1;
		transition-duration: 0.01ms;
	}

</style>
