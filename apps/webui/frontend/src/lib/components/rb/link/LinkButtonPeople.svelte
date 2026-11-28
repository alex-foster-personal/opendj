<script lang="ts">
	/**
	 * Inside the top bar LINK button (mock v5 V3-1): a face per linked DJ with
	 * their initial (M-04; yours active blue, the other DJ's Link purple --rb-link-them,
	 * M-40), the lock dot (M-05: green locked, amber settling, red alone; the
	 * word is in the hover), and one 4-beat meter row per DJ, each lit at that
	 * DJ's master-deck beat (M-03; bar 1 lights red). The rows tick on a 40 ms
	 * timer while Link is joined and write state only when a lit cell changes.
	 */
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import { linkFaces, linkLockDot, type PersonRow } from '$lib/rb/link/link-people';
	import { peopleBeatsInBar } from '$lib/rb/link/link-people.svelte';
	import { LINK_QUANTUM_DEFAULT } from '$lib/rb/link/link-view';

	/** `lit`: the button wears the accent fill, so your blue marks switch to the button's ink. */
	let { rows, lit = false }: { rows: PersonRow[]; lit?: boolean } = $props();

	const faces = $derived(linkFaces(rows));
	const dot = $derived(linkLockDot(linkSession));
	const quantum = $derived(linkSession.quantum > 0 ? linkSession.quantum : LINK_QUANTUM_DEFAULT);
	const cells = $derived(Array.from({ length: quantum }, (_, i) => i));
	const meterRows = $derived(rows.filter((r) => r.meter !== null));

	let beats = $state<{ local: number | null; peer: number | null }>({ local: null, peer: null });
	$effect(() => {
		if (!linkSession.enabled) return;
		const timer = setInterval(() => {
			const next = peopleBeatsInBar(performance.now());
			if (next.local !== beats.local || next.peer !== beats.peer) beats = next;
		}, 40);
		return () => {
			clearInterval(timer);
			beats = { local: null, peer: null };
		};
	});
</script>

<span class="head"
	>B2B LINK{#if linkSession.enabled}
		<span class="faces" class:lit data-testid="link-faces">
			{#each faces as face (face.id)}
				<span class="face kind-{face.kind}" title={face.title} data-face={face.id}
					>{face.initial}</span
				>
			{/each}
		</span>
		{#if dot !== null}
			<span
				class="dot tone-{dot.tone}"
				title={`${dot.word}: ${dot.title}`}
				data-testid="link-lock-dot"
				data-lock-word={dot.word}
				aria-label={`Link ${dot.word}`}
			></span>
		{/if}
	{/if}</span
>
<span class="meters" class:lit data-testid="link-mini-meter">
	{#each linkSession.enabled ? meterRows : [] as row (row.id)}
		{@const at = row.meter === 'local' ? beats.local : beats.peer}
		<span
			class="mrow kind-{row.face.kind}"
			data-meter={row.meter}
			data-link-active-beat={at ?? -1}
			title={`${row.name}'s master deck: ${at === null ? 'no beat (not playing, or no beatgrid)' : `beat ${at + 1} of ${quantum}`}. Red is beat 1.`}
		>
			{#each cells as i (i)}<i class:hit={i === at} class:one={i === 0}></i>{/each}
		</span>
	{:else}
		<span class="mrow idle"
			>{#each cells as i (i)}<i></i>{/each}</span
		>
	{/each}
</span>

<style>
	.head {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: 5px;
		white-space: nowrap;
	}
	.faces {
		display: inline-flex;
	}
	.face {
		width: 14px;
		height: 14px;
		border-radius: 50%;
		display: inline-grid;
		place-items: center;
		font-size: 10px;
		font-weight: 700;
		line-height: 1;
		letter-spacing: 0;
		border: 1px solid var(--rb-panel);
		flex: none;
	}
	.face + .face {
		margin-left: -3px;
	}
	.face.kind-me {
		background: var(--rb-accent);
		color: var(--rb-on-accent);
	}
	.face.kind-them {
		background: var(--rb-link-them);
		color: var(--rb-link-them-ink);
	}
	.face.kind-other {
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		border-color: var(--rb-border);
	}
	.dot {
		width: 7px;
		height: 7px;
		border-radius: 50%;
		flex: none;
	}
	.dot.tone-ok {
		background: var(--rb-link-ok);
	}
	.dot.tone-warn {
		background: var(--rb-link-warn);
	}
	.dot.tone-bad {
		background: var(--rb-link-bad);
	}
	.meters {
		display: grid;
		gap: 2px;
		width: 100%;
	}
	.mrow {
		display: grid;
		grid-auto-flow: column;
		grid-auto-columns: 1fr;
		gap: 2px;
	}
	.mrow i {
		display: block;
		height: 3px;
		border-radius: 1px;
		background: currentColor;
		opacity: 0.3;
	}
	.mrow.kind-me i.hit {
		background: var(--rb-accent);
		opacity: 1;
	}
	.mrow.kind-them i.hit {
		background: var(--rb-link-them);
		opacity: 1;
	}
	.faces.lit .face {
		border-color: currentColor;
	}
	.meters.lit .mrow.kind-me i.hit {
		background: currentColor;
	}
	.mrow i.hit.one {
		background: var(--rb-link-bar-line);
		opacity: 1;
	}
</style>
