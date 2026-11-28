<script lang="ts">
	/**
	 * M-14 (mock v5 V3-3): a person's mini 4-beat meter in the panel's people
	 * list, lit at their master-deck beat in the bar (beat 1 red). Same source as
	 * the rows in the B2B LINK button (`peopleBeatsInBar`); ticks every 40 ms
	 * while mounted and writes state only when the lit cell changes.
	 */
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import { peopleBeatsInBar } from '$lib/rb/link/link-people.svelte';
	import { LINK_QUANTUM_DEFAULT } from '$lib/rb/link/link-view';

	let {
		which,
		kind,
		name
	}: { which: 'local' | 'peer'; kind: 'me' | 'them' | 'other'; name: string } = $props();

	const quantum = $derived(linkSession.quantum > 0 ? linkSession.quantum : LINK_QUANTUM_DEFAULT);
	const cells = $derived(Array.from({ length: quantum }, (_, i) => i));
	let at = $state<number | null>(null);
	$effect(() => {
		const timer = setInterval(() => {
			const beats = peopleBeatsInBar(performance.now());
			const next = which === 'local' ? beats.local : beats.peer;
			if (next !== at) at = next;
		}, 40);
		return () => clearInterval(timer);
	});
</script>

<span
	class="pmeter kind-{kind}"
	role="img"
	aria-label={`${name}'s master deck beat`}
	title={`${name}'s master deck: ${at === null ? 'no beat (not playing, or no beatgrid)' : `beat ${at + 1} of ${quantum}`}. Red is beat 1.`}
	data-person-meter={which}
	data-link-active-beat={at ?? -1}
>
	{#each cells as i (i)}<i class:hit={i === at} class:one={i === 0}></i>{/each}
</span>

<style>
	.pmeter {
		display: grid;
		grid-auto-flow: column;
		grid-auto-columns: 1fr;
		gap: 2px;
		width: 48px;
	}
	.pmeter i {
		display: block;
		height: 4px;
		border-radius: 1px;
		background: var(--rb-border);
	}
	.pmeter.kind-me i.hit {
		background: var(--rb-accent);
	}
	.pmeter.kind-them i.hit {
		background: var(--rb-link-them);
	}
	.pmeter i.hit.one {
		background: var(--rb-link-bar-line);
	}
</style>
