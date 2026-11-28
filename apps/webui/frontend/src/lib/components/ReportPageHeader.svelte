<script lang="ts">
	/**
	 * Report page head shared by /library-wheel and /play-analytics: an optional
	 * eyebrow, the title, an optional subtitle and a control on the right.
	 * Reuses the shell's admin-page-head and admin-lede classes.
	 */
	import type { Snippet } from 'svelte';

	let {
		eyebrow,
		title,
		subtitle,
		controls,
		controlMinWidth = '150px'
	}: {
		eyebrow?: string;
		title: string;
		subtitle?: string;
		controls?: Snippet;
		controlMinWidth?: string;
	} = $props();
</script>

<header
	class="admin-page-head report-page-header"
	style:--report-control-min-width={controlMinWidth}
>
	<div>
		{#if eyebrow}<p class="eyebrow">{eyebrow}</p>{/if}
		<h2>{title}</h2>
		{#if subtitle}<p class="admin-lede subtitle">{subtitle}</p>{/if}
	</div>
	{#if controls}{@render controls()}{/if}
</header>

<style>
	.eyebrow {
		margin: 0;
		color: var(--accent);
		font-size: 0.68rem;
		font-weight: 800;
		letter-spacing: 0.16em;
	}
	.report-page-header :global(label) {
		display: grid;
		gap: 3px;
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
		text-transform: uppercase;
		letter-spacing: 0.05em;
	}
	.report-page-header :global(label select) {
		min-width: var(--report-control-min-width);
		text-transform: none;
		letter-spacing: 0;
	}
</style>
