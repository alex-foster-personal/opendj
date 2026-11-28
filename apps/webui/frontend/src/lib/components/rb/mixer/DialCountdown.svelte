<script lang="ts">
	/**
	 * DIALQ: the small countdown beside a queued move's ghost. The number is the beats (or
	 * seconds) left; the circle outline around it fills once per beat (once per second
	 * without a grid). The fill is a CSS animation restarted per beat by `{#key}`, so the
	 * page schedules no animation frame for it.
	 */
	let {
		countdown,
		testId
	}: {
		countdown: { label: string; left: number; unit: 'beats' | 'seconds'; period_ms: number };
		testId: string;
	} = $props();

	const R = 6;
	const CIRCUMFERENCE = 2 * Math.PI * R;
</script>

<span
	class="dialq-countdown"
	data-testid={testId}
	data-unit={countdown.unit}
	data-left={countdown.left}
	title={countdown.unit === 'beats'
		? `Starts in ${countdown.left} beat${countdown.left === 1 ? '' : 's'}`
		: `Starts in ${countdown.left} s (no beatgrid, counting seconds)`}
>
	<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
		<circle cx="8" cy="8" r={R} class="track" />
		{#key countdown.left}
			<circle
				cx="8"
				cy="8"
				r={R}
				class="fill"
				stroke-dasharray={CIRCUMFERENCE.toFixed(2)}
				style={`--dialq-period: ${Math.round(countdown.period_ms)}ms; --dialq-circ: ${CIRCUMFERENCE.toFixed(2)};`}
			/>
		{/key}
	</svg>
	<span class="num">{countdown.label}</span>
</span>

<style>
	.dialq-countdown {
		position: absolute;
		top: -4px;
		right: calc(50% + var(--knob-dial-size, 30px) / 2 - 2px);
		display: inline-grid;
		place-items: center;
		width: 16px;
		height: 16px;
		pointer-events: none;
		color: var(--rb-accent);
		font-variant-numeric: tabular-nums;
	}
	svg,
	.num {
		grid-area: 1 / 1;
	}
	.num {
		font-size: 8px;
		line-height: 1;
	}
	circle {
		fill: none;
		stroke-width: 1.2;
	}
	.track {
		stroke: color-mix(in srgb, var(--rb-accent) 25%, transparent);
	}
	.fill {
		stroke: var(--rb-accent);
		transform: rotate(-90deg);
		transform-origin: 8px 8px;
		stroke-dashoffset: var(--dialq-circ);
		animation: dialq-fill var(--dialq-period) linear forwards;
	}
	@keyframes dialq-fill {
		to {
			stroke-dashoffset: 0;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.fill {
			animation: none;
			stroke-dashoffset: 0;
		}
	}
</style>
