<script lang="ts">
	/**
	 * LINK-43: the YOUR TURN / THEIR TURN button beside the top bar LINK button
	 * while Link is on. The lock state is the dot inside LINK (M-05, mock v5
	 * V3-1), its word in the dot's hover, so there is no separate chip here.
	 * B2BDEMO-05: while the demo partner runs, a DEMO chip sits beside LINK.
	 * LINK-106 (the maintainer, Mon 12 Oct 2026): DEMO, YOUR TURN and SHOUT all sit inside the purple
	 * LINK section (`TopBarLiveControl.svelte` draws its frame), in that order.
	 */
	import { onDestroy } from 'svelte';
	import { b2bDemo, watchB2bDemo } from '$lib/rb/link/b2b-demo.svelte';
	import LinkTurnButton from './LinkTurnButton.svelte';
	import B2bShoutButton from './B2bShoutButton.svelte';
	import type { LinkPanelCommand } from './link-commands';

	let { send }: { send: (command: LinkPanelCommand) => unknown } = $props();
	onDestroy(watchB2bDemo());
	const demo = $derived(b2bDemo.status?.active === true);
</script>

{#if demo}<span
		class="demo-chip"
		data-testid="link-topbar-demo"
		title="DEMO: the other DJ is the scripted demo partner on this laptop and Link is simulated. Exit it in the B2B panel."
		>DEMO</span
	>{/if}

<span class="link-turn-slot"><LinkTurnButton {send} /></span>
<B2bShoutButton />

<style>
	.demo-chip {
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		font-weight: 700;
		padding: 2px 6px;
		border-radius: 3px;
		border: 1px solid currentColor;
		line-height: 1;
		white-space: nowrap;
		color: var(--rb-link-warn);
		margin-left: 6px;
	}
	/* LINK-41: 6 px between LINK and the turn button. */
	.link-turn-slot {
		display: inline-flex;
		margin-left: 6px;
	}
</style>
