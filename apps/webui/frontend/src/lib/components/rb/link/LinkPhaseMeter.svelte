<script lang="ts">
	/**
	 * LINK-20 / LINK-33: the 4-beat phase meter. One cell per beat of the Link
	 * quantum; the cell for the session's current beat lights, the bar's first
	 * beat is emphasized. Every meter on screen reads the ONE shared loop in
	 * link-phase-clock.svelte.ts (no second rAF per meter), held only while Link
	 * is live. Not connected: no cell lights and no loop runs (never fake beats).
	 * `mini` is the small copy under the LINK label in the top bar button.
	 */
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import { LINK_QUANTUM_DEFAULT } from '$lib/rb/link/link-view';
	import { acquireLinkPhaseClock, linkPhase } from './link-phase-clock.svelte';

	let { variant = 'meter' }: { variant?: 'meter' | 'mini' } = $props();

	const quantum = $derived(linkSession.quantum > 0 ? linkSession.quantum : LINK_QUANTUM_DEFAULT);
	const cells = $derived(Array.from({ length: quantum }, (_, i) => i));
	const live = $derived(
		linkSession.connected && linkSession.bpm !== null && linkSession.beat !== null
	);
	const activeBeat = $derived(live ? linkPhase.activeBeat : -1);

	$effect(() => {
		if (!live) return;
		return acquireLinkPhaseClock();
	});

	const meterTitle = $derived(
		live
			? `Link phase: beat ${activeBeat + 1} of ${quantum} in the session bar (quantum ${quantum}). Every laptop in the session lights the same cell at the same time.`
			: 'Link phase: not shown until this laptop is connected to a Link session.'
	);
</script>

<span
	class="phase-meter"
	class:mini={variant === 'mini'}
	class:live
	role="img"
	aria-label={meterTitle}
	title={meterTitle}
	data-link-active-beat={activeBeat}
	data-testid={variant === 'mini' ? 'link-mini-meter' : 'link-phase-meter'}
>
	{#each cells as i (i)}
		<span class="cell" class:downbeat={i === 0} class:lit={i === activeBeat}></span>
	{/each}
</span>

<style>
	.phase-meter {
		display: grid;
		grid-auto-flow: column;
		grid-auto-columns: 1fr;
		gap: 3px;
		height: 18px;
	}
	/* LINK-41: the mini meter inside the LINK button draws in the button's own
	   ink (currentColor), so it reads on the raised fill AND on the lit accent
	   fill: unlit cells at 35%, the current beat solid, bar 1 a taller cell. */
	.phase-meter.mini {
		display: grid;
		grid-auto-columns: 1fr;
		gap: 2px;
		height: 4px;
		width: 100%;
		align-items: end;
	}
	.phase-meter.mini .cell {
		border-radius: 1px;
		border-width: 0;
		height: 3px;
		background: currentColor;
		opacity: 0.35;
	}
	.phase-meter.mini .cell.downbeat {
		height: 4px;
	}
	.phase-meter.mini .cell.lit,
	.phase-meter.mini .cell.downbeat.lit {
		background: currentColor;
		opacity: 1;
	}
	.phase-meter.mini:not(.live) .cell {
		opacity: 0.25;
	}
	.cell {
		display: block;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		background: transparent;
		transition: background 120ms ease-out;
	}
	.phase-meter:not(.live) .cell {
		opacity: 0.4;
	}
	.cell.downbeat {
		border-color: var(--rb-link-bar-line);
	}
	.phase-meter .cell.lit {
		background: var(--rb-link-beat);
		transition: none;
	}
	.phase-meter .cell.downbeat.lit {
		background: var(--rb-link-onair);
	}
	@media (prefers-reduced-motion: reduce) {
		.cell {
			transition: none;
		}
	}
</style>
