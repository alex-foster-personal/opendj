<script lang="ts">
	// Props-only half of CrateDesk: the Library workspace grid. Every region
	// is a container (stores, engine, backend), so CrateDesk passes each one
	// in as a snippet and this file owns only the layout.
	//
	// SKINLAYOUT-8869 / #10199: `layout` is the effective library preset (override
	// when set, else the skin's SKIN_LAYOUT entry). Each preset is a grid-area map below over the
	// same regions; 'three-panel' adds the nowplaying and playingon regions.
	import type { Snippet } from 'svelte';
	import type { LibraryLayout } from '$lib/rb/skin-layout';
	import { libraryDeskArrangement } from '$lib/library/library-desk-layout';

	let {
		layout = 'crate-desk',
		topbar,
		preview,
		browser,
		inspector,
		nowplaying,
		playingon,
		overlay,
		ojOpen = false
	}: {
		layout?: LibraryLayout;
		topbar: Snippet;
		preview: Snippet;
		browser: Snippet;
		inspector: Snippet;
		nowplaying?: Snippet;
		playingon?: Snippet;
		/** TRACKDRAWER-16488: drawn over the desk inside the library theme (the track detail drawer). */
		overlay?: Snippet;
		/** OJ's full panel is open: the desk gives up the dock's width so the details stay beside it. */
		ojOpen?: boolean;
	} = $props();
	// Measured in the browser; until then (and in SSR) the two-column layout of old.
	let deskWidth = $state<number | undefined>(undefined);
	let deskEl = $state<HTMLDivElement | undefined>(undefined);
	/** Rail and playlist tree left of the track list; fixed while the desk reflows. */
	function listInset(desk: HTMLDivElement): number {
		const list = desk.querySelector('.list-panel');
		if (list === null) return 0;
		return list.getBoundingClientRect().left - desk.getBoundingClientRect().left;
	}
	const arrangement = $derived(
		deskWidth === undefined || deskEl === undefined
			? 'columns'
			: libraryDeskArrangement(deskWidth, listInset(deskEl))
	);
	const threePanel = $derived(
		layout === 'three-panel' && nowplaying !== undefined && playingon !== undefined
	);
</script>

<div
	class="perf-root library-root"
	data-testid="library-workspace"
	data-layout={threePanel ? 'three-panel' : 'crate-desk'}
	data-oj={ojOpen ? 'docked' : 'closed'}
>
	{@render topbar()}
	{#if threePanel}
		<div class="desk">
			{@render browser()}
			{@render nowplaying?.()}
		</div>
		<div class="player">
			{@render preview()}
			{@render playingon?.()}
		</div>
	{:else}
		{@render preview()}
		<div
			class="desk"
			data-arrangement={arrangement}
			bind:clientWidth={deskWidth}
			bind:this={deskEl}
		>
			{@render browser()}
			{@render inspector()}
		</div>
	{/if}
	{@render overlay?.()}
</div>

<style>
	.library-root {
		position: fixed;
		inset: 0;
		display: grid;
		grid-template-areas:
			'topbar'
			'preview'
			'desk';
		grid-template-rows: var(--rb-topbar-h) 48px minmax(0, 1fr);
		background: var(--rb-bg);
	}
	.desk {
		grid-area: desk;
		display: grid;
		grid-template-areas: 'browser inspector';
		grid-template-columns: minmax(0, 1fr) 300px;
		min-height: 0;
	}
	/* OJ's panel is a fixed right dock; the desk ends where it starts, so details and OJ sit side by side. */
	.library-root[data-oj='docked'] {
		padding-right: var(--assistant-dock-width, 0px);
	}
	/* Too narrow for the list's minimum beside the details: details go under the list. */
	.desk[data-arrangement='stacked'] {
		grid-template-areas: 'browser' 'inspector';
		grid-template-columns: minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr) minmax(0, 40%);
	}
	/* Three-panel: Your Library (the browser's tree, left) and the track list
	 * (center) stay one BrowserPanel; Now Playing sits right at 320 px; the
	 * player strip runs along the bottom. Widths mimic the reference desktop
	 * layout: 8 px gutters, rounded panels. */
	.library-root[data-layout='three-panel'] {
		grid-template-areas:
			'topbar'
			'desk'
			'player';
		grid-template-rows: var(--rb-topbar-h) minmax(0, 1fr) auto;
	}
	.library-root[data-layout='three-panel'] .desk {
		grid-template-areas: 'browser nowplaying';
		grid-template-columns: minmax(0, 1fr) 320px;
		gap: 8px;
		padding: 8px 8px 0;
	}
	/* The browser's own regions take the panel look: rounded tree and list
	 * panels with a gutter, source tabs as pill chips. Scoped to this
	 * layout so Gig's browser and the other skins are untouched. */
	.library-root[data-layout='three-panel'] :global(.rb-browser .tree-panel),
	.library-root[data-layout='three-panel'] :global(.rb-browser .list-panel) {
		border-radius: 8px;
		background: var(--rb-panel);
		overflow: hidden;
	}
	.library-root[data-layout='three-panel'] :global(.view-tabs .vt) {
		border-radius: 999px;
		padding: 4px 12px;
		border: none;
		background: var(--rb-bg);
		color: var(--rb-text);
		font-weight: 600;
	}
	.library-root[data-layout='three-panel'] :global(.view-tabs .vt[aria-selected='true']) {
		background: var(--rb-text);
		color: var(--rb-bg);
	}
	.player {
		grid-area: player;
		display: grid;
		grid-template-areas: 'preview' 'playingon';
		grid-template-rows: 48px auto;
		padding-top: 8px;
	}
</style>
