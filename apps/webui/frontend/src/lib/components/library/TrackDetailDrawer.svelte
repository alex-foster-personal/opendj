<script lang="ts">
	// TRACKDRAWER-16488: the full track record in a drawer over the Crate Desk,
	// in the library's own theme. Nothing navigates, so the library's scroll,
	// selection and preview playback are exactly as they were on Back or Esc.
	// The record body is a lazy chunk: the desk pays for it on first open only.
	import type { Component } from 'svelte';
	import { onMount, tick } from 'svelte';
	import {
		closeTrackDetail,
		mountTrackDetailDrawer,
		trackDetailDrawer
	} from '$lib/library/track-detail-drawer.svelte';

	onMount(mountTrackDetailDrawer);

	let TrackDetail = $state<Component<{ stableId: string }> | null>(null);
	let loadFailure = $state<string | null>(null);
	let backButton = $state<HTMLButtonElement | undefined>(undefined);
	const stableId = $derived(trackDetailDrawer.stable_id);

	$effect(() => {
		if (stableId === null || TrackDetail !== null) return;
		loadFailure = null;
		import('$lib/components/track/TrackDetail.svelte').then(
			(module) => (TrackDetail = module.default),
			(err: unknown) =>
				(loadFailure = `Track details failed to load: ${err instanceof Error ? err.message : String(err)}. Reload the page to retry.`)
		);
	});

	$effect(() => {
		if (stableId === null) return;
		void tick().then(() => backButton?.focus({ preventScroll: true }));
	});

	function onWindowKeydown(event: KeyboardEvent): void {
		if (stableId === null || event.key !== 'Escape' || event.defaultPrevented) return;
		event.preventDefault();
		event.stopPropagation();
		closeTrackDetail();
	}
</script>

<svelte:window onkeydowncapture={onWindowKeydown} />

{#if stableId !== null}
	<button
		type="button"
		class="scrim"
		aria-label="Close track details and return to the library"
		tabindex="-1"
		onclick={closeTrackDetail}
	></button>
	<div
		class="drawer"
		role="dialog"
		aria-modal="false"
		aria-label="Track details"
		data-testid="track-detail-drawer"
	>
		<header>
			<button
				type="button"
				class="back"
				data-testid="track-detail-back"
				title="Back to the library (Esc)"
				bind:this={backButton}
				onclick={closeTrackDetail}
				><svg viewBox="0 0 10 10" width="10" height="10" aria-hidden="true"
					><path
						d="M6.5 1.5 L3 5 L6.5 8.5"
						fill="none"
						stroke="currentColor"
						stroke-width="1.5"
					/></svg
				>
				Library</button
			>
			<span class="hint">Esc to close</span>
		</header>
		<div class="body">
			{#if loadFailure !== null}
				<p class="error" role="alert">{loadFailure}</p>
			{:else if TrackDetail === null}
				<p class="dim">Loading...</p>
			{:else}
				{#key stableId}<TrackDetail {stableId} />{/key}
			{/if}
		</div>
	</div>
{/if}

<style>
	.scrim {
		position: fixed;
		inset: 0;
		z-index: 70;
		border: none;
		padding: 0;
		background: rgba(0, 0, 0, 0.35);
		cursor: default;
	}
	.drawer {
		position: fixed;
		top: 0;
		right: 0;
		bottom: 0;
		z-index: 71;
		width: min(520px, calc(100vw - 48px));
		display: flex;
		flex-direction: column;
		background: var(--rb-panel);
		border-left: 1px solid var(--rb-border);
		box-shadow: -8px 0 24px rgba(0, 0, 0, 0.45);
		color: var(--rb-text);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-browser);
	}
	header {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 8px 12px;
		border-bottom: 1px solid var(--rb-border);
	}
	.back {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		padding: 4px 10px;
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		font: inherit;
		cursor: pointer;
	}
	.back:hover,
	.back:focus-visible {
		border-color: var(--rb-accent);
	}
	.hint,
	.dim {
		color: var(--rb-text-dim);
	}
	.error {
		color: var(--rb-red);
	}
	.body {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: 10px 14px 16px;
	}
	.body :global(h2) {
		margin: 4px 0;
		font-size: 15px;
	}
	.body :global(h3) {
		margin: 14px 0 6px;
		font-size: 11px;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--rb-text-dim);
	}
	.body :global(input),
	.body :global(textarea) {
		box-sizing: border-box;
		max-width: 100%;
		background: var(--rb-bg);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		font: inherit;
		padding: 4px 6px;
	}
	.body :global(textarea) {
		width: 100%;
	}
	.body :global(button) {
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		font: inherit;
		cursor: pointer;
	}
	.body :global(.chip) {
		display: inline-block;
		margin: 0 4px 4px 0;
		padding: 1px 6px;
		border-radius: 10px;
		background: var(--rb-panel-raised);
	}
	.body :global(a) {
		color: var(--rb-accent-text);
	}
</style>
