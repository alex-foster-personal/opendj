<script module lang="ts">
	let clipSeq = 0;
</script>

<script lang="ts">
	/**
	 * OJ's glass as a loading gauge (OJ-16183): the same glass and face as the sidebar's
	 * OjGlassGraphic (Glass R, Pulp Pixel, by OJ_GLASS_VARIANT), with the juice standing at
	 * `level` (0..1). The pixel glass fills a row at a time. Transform only, so the fill never
	 * costs a frame of JavaScript; the face stays still while it loads.
	 */
	import OjGlassGraphic from '$lib/components/assistant/OjGlassGraphic.svelte';
	import { OJ_GLASS_VARIANT } from '$lib/components/assistant/oj-glass-variants';

	let { level, size = 28 }: { level: number; size?: number } = $props();

	const clipId = `launch-glass-clip-${++clipSeq}`;
	const clamped = $derived(Math.max(0, Math.min(1, level)));
	const STILL = { idleGestures: false, bubbles: false, fillMode: 'static' } as const;
</script>

<span class="launch-glass" aria-hidden="true" data-level={clamped.toFixed(3)}>
	<OjGlassGraphic
		classes="oj-glass idle still"
		state="idle"
		bubbles={false}
		effective={STILL}
		{size}
		{clipId}
		variant={OJ_GLASS_VARIANT}
		level={clamped}
	/>
</span>

<style>
	.launch-glass {
		display: inline-flex;
		flex: none;
		line-height: 0;
	}
	.launch-glass :global(.juice-level) {
		transition: transform 250ms steps(2, end);
	}
	@media (prefers-reduced-motion: reduce) {
		.launch-glass :global(.juice-level) {
			transition: none;
		}
	}
</style>
