<script lang="ts">
	/**
	 * M-09 (mock v5 top bar): the Link session tempo, "124.00 BPM", in a box at
	 * the right of the top bar on both laptops while B2B Link is joined. Text and
	 * title come from `linkReadouts`, the same values the panel and the agent
	 * mirror read (`link_session.bpm`).
	 */
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import { linkReadouts } from '$lib/rb/link/link-view';

	const bpm = $derived(linkReadouts(linkSession).bpm);
</script>

{#if linkSession.enabled}
	<span
		class="session-bpm num"
		title={`${bpm.title}. The same on every linked laptop.`}
		data-testid="link-topbar-bpm"
		>{bpm.text}{#if linkSession.bpm !== null}{' '}<span class="unit">BPM</span>{/if}</span
	>
{/if}

<style>
	.session-bpm {
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		font-weight: 600;
		font-variant-numeric: tabular-nums;
		color: var(--rb-text);
		padding: 3px 6px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		white-space: nowrap;
		line-height: 1;
		margin-right: 6px;
	}
	.unit {
		color: var(--rb-text-dim);
	}
</style>
