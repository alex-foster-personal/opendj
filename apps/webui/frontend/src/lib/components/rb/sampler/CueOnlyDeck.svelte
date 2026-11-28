<script lang="ts">
	/**
	 * CUE-only deck inside the edit modal (spec 7.4, mock `.cuedeck`): a play/pause drawn with a
	 * headphones glyph (it previews in the headphones), a
	 * large copy of the tab's 3-band wave with the region's beatgrid (downbeats brighter) and
	 * a playhead moved by transform only. It is the tab waveform's preview (`togglePreview`,
	 * cue bus only, one preview at a time). Until an audio engine registers it says it is not
	 * ready and CUE is disabled: nothing pretends to play.
	 */
	import { onMount } from 'svelte';
	import { sampler, slotPhase, togglePreview } from '$lib/player/sampler/sampler-store.svelte';
	import type { SamplerSlot } from '$lib/player/sampler/sampler-types';
	import { uiPrefs } from '$lib/rb/prefs.svelte';
	import { effectiveWavePalette, effectiveWaveScheme } from '$lib/rb/ui-skin';
	import { resolveWaveBandColors } from '$lib/rb/wave-palette';
	import { PLAY_TRIANGLE_PATH } from '$lib/ui/icon-glyphs';
	import { CUE_DECK_WAVE_FILL, drawRegionBeats, drawRegionPeaks } from './region-wave-draw';

	let { slot, info }: { slot: SamplerSlot; info: string } = $props();

	const CUE_TIP =
		'Preview in the headphones: plays this sample in your headphones only, beat and key matched to the master deck. Nothing reaches the speakers.';
	const STOP_TIP = 'Stop the headphone preview';
	/** Headphones glyph beside play or pause, so the button says where it plays (owner, Mon 16 Nov). */
	const HEADPHONES_PATH =
		'M3 12v-1a6 6 0 0 1 12 0v1 M3 12h2.5v4.5H4a1 1 0 0 1-1-1z M15 12h-2.5v4.5H14a1 1 0 0 0 1-1z';
	const NOT_READY = "Not ready: the sampler's audio engine has not loaded, so CUE cannot play yet.";

	const ready = $derived(sampler.engineReady);
	const previewing = $derived(slotPhase(slot.slot_id) === 'previewing');
	const colors = $derived(
		resolveWaveBandColors(
			effectiveWaveScheme(uiPrefs.theme, uiPrefs.ui_skin),
			effectiveWavePalette(uiPrefs.wave_palette, uiPrefs.ui_skin)
		)
	);

	let canvas: HTMLCanvasElement | undefined = $state();
	let ph: HTMLElement | undefined = $state();

	function redraw(): void {
		if (!canvas || canvas.clientWidth === 0) return;
		drawRegionPeaks(canvas, slot.peaks, colors, CUE_DECK_WAVE_FILL);
		drawRegionBeats(canvas, slot.beats, slot.settings.downbeat_offset);
	}
	onMount(() => {
		if (canvas === undefined) return;
		const ro = new ResizeObserver(redraw);
		ro.observe(canvas);
		return () => ro.disconnect();
	});
	$effect(redraw);

	/** Move the playhead to `fraction` (0..1) of the region; the engine's frame loop calls it. */
	export function paint(fraction: number): void {
		if (!ph || !canvas) return;
		const f = Math.min(1, Math.max(0, fraction));
		ph.style.transform = `translateX(${(f * (canvas.clientWidth - 2)).toFixed(1)}px)`;
	}
</script>

<div class="cuedeck">
	<div class="chead">
		<button
			type="button"
			class="cuebtn"
			aria-pressed={previewing}
			aria-label={previewing ? STOP_TIP : 'Preview in the headphones'}
			disabled={!ready}
			data-tip={!ready ? NOT_READY : previewing ? STOP_TIP : CUE_TIP}
			title={!ready ? NOT_READY : previewing ? STOP_TIP : CUE_TIP}
			onclick={() => void togglePreview(slot, previewing)}
			>{#if previewing}<svg class="pp" viewBox="0 0 16 16" aria-hidden="true" data-glyph="pause"
					><rect x="3.5" y="3" width="3" height="10" rx="0.6" fill="currentColor" /><rect
						x="9.5"
						y="3"
						width="3"
						height="10"
						rx="0.6"
						fill="currentColor"
					/></svg
				>{:else}<svg class="pp" viewBox="0 0 16 16" aria-hidden="true" data-glyph="play"
					><path d={PLAY_TRIANGLE_PATH} fill="currentColor" /></svg
				>{/if}<svg class="hp" viewBox="0 0 18 18" aria-hidden="true" data-glyph="headphones"
				><path
					d={HEADPHONES_PATH}
					fill="none"
					stroke="currentColor"
					stroke-width="1.6"
					stroke-linejoin="round"
				/></svg
			></button
		>
		{#if ready}
			<span class="cinfo">{info}</span>
		{:else}
			<span class="cinfo notready" role="status" data-testid="cue-deck-not-ready">{NOT_READY}</span>
		{/if}
	</div>
	<div class="cwrap">
		<canvas bind:this={canvas}></canvas><i class="cph" class:on={previewing} bind:this={ph}></i>
	</div>
</div>

<style>
	.cuedeck {
		border: 1px solid var(--es-cuedeck-border);
		border-radius: 5px;
		background: var(--es-cuedeck-bg);
		padding: 8px;
		display: grid;
		gap: 6px;
	}
	.chead {
		display: flex;
		align-items: center;
		gap: 8px;
		font: 12px var(--es-font-mono);
		color: var(--es-muted);
	}
	.cuebtn {
		font: 14px var(--es-font-display);
		letter-spacing: 0.6px;
		border: 1px solid var(--es-deck-a);
		color: var(--es-deck-a);
		background: transparent;
		border-radius: 4px;
		padding: 2px 10px;
		cursor: pointer;
		min-width: 64px;
		height: 28px;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 6px;
	}
	.cuebtn .pp {
		width: 13px;
		height: 13px;
	}
	.cuebtn .hp {
		width: 17px;
		height: 17px;
	}
	.cuebtn[aria-pressed='true'] {
		background: var(--es-deck-a);
		color: var(--es-cue-ink);
	}
	.cuebtn:disabled {
		border-color: var(--es-border-strong);
		color: var(--es-dim);
		cursor: not-allowed;
	}
	.notready {
		color: var(--es-warn);
	}
	.cwrap {
		position: relative;
		height: 84px;
	}
	canvas {
		width: 100%;
		height: 100%;
		display: block;
	}
	.cph {
		position: absolute;
		top: 0;
		bottom: 0;
		left: 0;
		width: 2px;
		background: var(--es-deck-a);
		display: none;
		will-change: transform;
	}
	.cph.on {
		display: block;
	}
</style>
