<script lang="ts">
	let {
		positionMs = 0,
		durationMs = null as number | null,
		label = 'Track position'
	}: {
		positionMs?: number;
		durationMs?: number | null;
		label?: string;
	} = $props();

	// PERFMODE-16548: the fill and its title change only when the change can be
	// seen (0.1% of the bar, about 1.3 px at 1280 px; the title by the second),
	// not on every 10 Hz position update: each change costs the page a frame.
	const pct = $derived(
		durationMs !== null && durationMs > 0
			? Math.floor(Math.min(100, Math.max(0, (positionMs / durationMs) * 100)) * 10) / 10
			: 0
	);
	const titleMs = $derived(Math.floor(positionMs / 1000) * 1000);
</script>

<div class="position-bar" data-testid="trackify-position-bar" aria-label={label}>
	<div
		class="position-fill"
		style={`transform: scaleX(${pct / 100})`}
		data-pct={pct}
		title={`${titleMs} ms of ${durationMs ?? 'unknown'} ms`}
	></div>
</div>

<style>
	.position-bar {
		width: 100%;
		height: 0.35rem;
		border-radius: 999px;
		background: color-mix(in srgb, var(--text) 18%, transparent);
		overflow: hidden;
	}
	/* PERFMODE-16546 / 16547: the fill steps with each 10 Hz position update and
	 * never animates. A transition restarted on every update kept the page
	 * drawing 60 frames a second for a step of under a pixel (a 6 minute track
	 * moves the bar about 0.35 px per update at 1280 px). */
	.position-fill {
		width: 100%;
		height: 100%;
		background: var(--accent, #4ea1ff);
		transform-origin: left center;
		will-change: transform;
	}
</style>
