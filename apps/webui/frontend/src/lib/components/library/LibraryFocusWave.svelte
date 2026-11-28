<script lang="ts">
	// LIBWS-16145: the Library preview bar draws the focused track with the deck's
	// own overview waveform (ANLZ waveform preview), across the bar's full width.
	// Only the focused row is fetched, once focus rests (library-focus-wave.ts),
	// through the shed-gated row-select prefetch; until the bands arrive the
	// listing's 120-column strip (the `fallback` snippet) stays in place.
	import type { Snippet } from 'svelte';
	import { onDestroy } from 'svelte';
	import { getAnlzEntry } from '$lib/components/rb/wave/anlz-cache.svelte';
	import { prefetchDeckStripAnlz } from '$lib/components/rb/deck/strip-anlz-prefetch';
	import { drawStripWaveform } from '$lib/components/rb/deck/strip-waveform-render';
	import { createFocusWaveFetcher, focusWaveBands } from '$lib/library/library-focus-wave';
	import {
		effectiveWaveformDesign,
		effectiveWavePalette,
		effectiveWaveScheme
	} from '$lib/rb/ui-skin';
	import { resolveStripBandColors } from '$lib/rb/wave-palette';
	import { uiPrefs } from '$lib/rb/prefs.svelte';
	import { devicePixelRatioNow } from '$lib/ui/device-pixel-ratio.svelte';

	const HEIGHT_PX = 28;

	let {
		stable_id,
		duration_ms,
		nowRatio = null,
		previewing = false,
		onseek,
		onstop,
		fallback
	}: {
		stable_id: string;
		duration_ms: number | null;
		nowRatio?: number | null;
		previewing?: boolean;
		onseek: (ratio: number) => void;
		/** Absent when the bar draws its own Stop for this row. */
		onstop?: (() => void) | undefined;
		fallback: Snippet;
	} = $props();

	const fetcher = createFocusWaveFetcher((id) => prefetchDeckStripAnlz(id), {
		setTimeout: (fn, ms) => setTimeout(fn, ms),
		clearTimeout: (id) => clearTimeout(id as ReturnType<typeof setTimeout>)
	});
	$effect(() => fetcher.focus(stable_id));
	onDestroy(() => fetcher.dispose());

	const bands = $derived(focusWaveBands(getAnlzEntry(stable_id)));
	let widthPx = $state(0);
	let canvas: HTMLCanvasElement | undefined = $state(undefined);
	const dpr = $derived(devicePixelRatioNow());

	$effect(() => {
		if (canvas === undefined || bands === null || widthPx <= 0) return;
		canvas.width = Math.round(widthPx * dpr);
		canvas.height = Math.round(HEIGHT_PX * dpr);
		const ctx = canvas.getContext('2d');
		if (ctx === null) throw new Error('LibraryFocusWave: 2d canvas context unavailable');
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		drawStripWaveform(ctx, {
			widthPx,
			heightPx: HEIGHT_PX,
			durationMs: duration_ms,
			waveform: bands,
			vocals: null,
			loop: null,
			loopCues: [],
			waveformDesign: effectiveWaveformDesign(uiPrefs.waveform_design, uiPrefs.ui_skin),
			bandColors: resolveStripBandColors(
				effectiveWaveScheme(uiPrefs.theme, uiPrefs.ui_skin),
				effectiveWavePalette(uiPrefs.wave_palette, uiPrefs.ui_skin)
			)
		});
	});

	const nowX = $derived(
		nowRatio === null || !Number.isFinite(nowRatio)
			? null
			: Math.min(1, Math.max(0, nowRatio)) * widthPx
	);
</script>

{#if bands === null}
	{@render fallback()}
{:else}
	<!-- svelte-ignore a11y_no_static_element_interactions, a11y_click_events_have_key_events -->
	<div
		class="focus-wave"
		data-testid="library-focus-wave"
		bind:clientWidth={widthPx}
		title="Click to preview from there"
		onclick={(e) => {
			const rect = e.currentTarget.getBoundingClientRect();
			if (rect.width > 0) onseek(Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width)));
		}}
	>
		<canvas bind:this={canvas} style={`width:${widthPx}px;height:${HEIGHT_PX}px`}></canvas>
		{#if nowX !== null}
			<span class="now" class:preview={previewing} style={`left:${nowX}px`} aria-hidden="true"
			></span>
		{/if}
		{#if previewing && onstop !== undefined}
			<button
				class="stop-preview"
				type="button"
				aria-label="STOP PREVIEW"
				title="Stop the preview of this track"
				onclick={(e) => {
					e.stopPropagation();
					onstop?.();
				}}
			>
				<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true">
					<rect x="1" y="1" width="8" height="8" fill="currentColor" />
				</svg>
			</button>
		{/if}
	</div>
{/if}

<style>
	.focus-wave {
		position: relative;
		flex: 1;
		min-width: 0;
		height: 28px;
		cursor: pointer;
	}
	canvas {
		display: block;
	}
	.now {
		position: absolute;
		top: 0;
		bottom: 0;
		width: 1px;
		margin-left: -0.5px;
		background: var(--rb-red, #d0342c);
		pointer-events: none;
	}
	.now.preview {
		background: var(--rb-orange, #f0a030);
	}
	.stop-preview {
		position: absolute;
		top: 0;
		right: 0;
		font-size: 10px;
		line-height: 1;
		padding: 2px 4px;
	}
</style>
