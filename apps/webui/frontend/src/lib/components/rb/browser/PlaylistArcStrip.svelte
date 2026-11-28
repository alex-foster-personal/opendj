<script lang="ts">
	// SVG arc strip of a playlist (issue #15734): energy and BPM lines per position,
	// the target energy dashed when any row has one, and the tempo-drift readout.
	import type { ArcRow } from '$lib/rb/playlist-arc';
	import { arcStripModel } from '$lib/rb/playlist-arc-strip';

	const DEFAULT_WIDTH = 320;
	const DEFAULT_HEIGHT = 64;

	let {
		rows,
		width = DEFAULT_WIDTH,
		height = DEFAULT_HEIGHT
	}: { rows: readonly ArcRow[]; width?: number; height?: number } = $props();

	const model = $derived(arcStripModel(rows, width, height));
</script>

{#if model.positions > 0}
	<figure class="arc-strip" data-testid="playlist-arc-strip" data-positions={model.positions}>
		<svg
			viewBox="0 0 {width} {height}"
			{width}
			{height}
			role="img"
			aria-label="Energy and BPM across {model.positions} tracks"
		>
			{#if model.targetRuns}
				{#each model.targetRuns as points, i (i)}
					<polyline
						class="target"
						data-series="target"
						{points}
						stroke-dasharray="4 3"
						fill="none"
					/>
				{/each}
			{/if}
			{#each model.energyRuns as points, i (i)}
				<polyline class="energy" data-series="energy" {points} fill="none" />
			{/each}
			{#each model.bpmRuns as points, i (i)}
				<polyline class="bpm" data-series="bpm" {points} fill="none" />
			{/each}
		</svg>
		{#if model.driftLabel}<figcaption class="drift">{model.driftLabel}</figcaption>{/if}
	</figure>
{/if}

<style>
	.arc-strip {
		margin: 0.5rem 0;
	}
	svg {
		display: block;
		overflow: visible;
	}
	polyline {
		stroke-width: 1.5;
		stroke-linejoin: round;
		stroke-linecap: round;
	}
	.energy {
		stroke: var(--rb-accent, var(--accent));
	}
	.bpm {
		stroke: var(--muted);
	}
	.target {
		stroke: var(--warning, #b8860b);
	}
	.drift {
		font-size: 0.8rem;
		color: var(--muted);
	}
</style>
