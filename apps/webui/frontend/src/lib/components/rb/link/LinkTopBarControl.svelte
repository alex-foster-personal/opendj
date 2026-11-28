<script lang="ts">
	/**
	 * The top bar's LINK slot (LINK-10/11). Until link.tempo_sync is on it renders
	 * the inert placeholder the top bar hands in, so the width tiers and the LESS
	 * view still evict it; once on, it loads the live B2B LINK button, so a build
	 * with the flag off never downloads it.
	 */
	import type { Snippet } from 'svelte';
	import type { LiveControlCommand } from './LinkTopBarButton.svelte';
	import { LINK_DISABLED_REASON, linkTempoAvailable } from '$lib/rb/link/link-tempo.svelte';

	let {
		send,
		inert,
		onPanelOpen
	}: {
		send: (command: LiveControlCommand) => unknown;
		inert: Snippet<[string]>;
		/** LINK-33: tells the top bar when the LINK panel opens or closes, so it hides the LINK explainer. */
		onPanelOpen?: (open: boolean) => void;
	} = $props();

	const live: boolean = $derived(linkTempoAvailable());
</script>

{#if live}
	{#await import('./LinkTopBarButton.svelte') then mod}
		<mod.default {send} {onPanelOpen} />
	{/await}
{:else}
	{@render inert(LINK_DISABLED_REASON)}
{/if}
