<script lang="ts">
	// PERFMODE-16136: the four-mode selector for bars without their own (Player,
	// and the app shell on Practice). Mode is captioned so it reads as the switch.
	import { page } from '$app/stores';
	import { APP_MODES } from '$lib/rb/app-mode';
	import ModeThumbnail from './ModeThumbnail.svelte';
	import { shellModeForPath } from '$lib/rb/app-mode';
	import { markLibraryModeExit } from '$lib/rb/library-mode-runtime';
	import { setAppMode } from '$lib/rb/prefs.svelte';

	let modePickerEl: HTMLDetailsElement | undefined = $state();
	let modeMenuEl: HTMLDivElement | undefined = $state();

	const activeMode = $derived(shellModeForPath($page.url.pathname, $page.url.search));

	function _selectAppMode(id: typeof activeMode.id): void {
		if (id === 'library') markLibraryModeExit();
		setAppMode(id);
		if (modePickerEl) modePickerEl.open = false;
	}

	function _dismissModeMenuOnOutsidePointer(event: PointerEvent): void {
		if (modePickerEl === undefined || !modePickerEl.open) return;
		const target = event.target;
		if (!(target instanceof Node)) return;
		if (modePickerEl.contains(target) || modeMenuEl?.contains(target)) return;
		modePickerEl.open = false;
	}

	function _dismissModeMenuOnEscape(event: KeyboardEvent): void {
		if (event.key !== 'Escape' || modePickerEl === undefined) return;
		modePickerEl.open = false;
	}
</script>

<svelte:window
	onpointerdown={_dismissModeMenuOnOutsidePointer}
	onkeydown={_dismissModeMenuOnEscape}
/>

<details class="mode-picker" bind:this={modePickerEl}>
	<summary class="mode-dd" aria-label="Choose app mode">
		<span class="mode-caption">Mode</span>
		{activeMode.label.toUpperCase()}
	</summary>
	<div class="mode-menu" bind:this={modeMenuEl} aria-label="App modes">
		<p class="mode-menu-heading">Choose app mode</p>
		{#each APP_MODES as mode (mode.id)}
			<a
				class="mode-card"
				data-testid="mode-card"
				href={mode.href}
				aria-current={mode.id === activeMode.id ? 'page' : undefined}
				onclick={() => _selectAppMode(mode.id)}
			>
				<ModeThumbnail iconId={mode.iconId} size="square" />
				<span class="mode-copy">
					<strong>{mode.label}</strong>
					<span class="mode-gain" data-testid="mode-gain">{mode.gain}</span>
				</span>
			</a>
		{/each}
	</div>
</details>

<style>
	.mode-picker {
		position: relative;
	}
	.mode-dd {
		display: flex;
		align-items: baseline;
		gap: 0.4rem;
		cursor: pointer;
		list-style: none;
		font-weight: 600;
	}
	.mode-dd::-webkit-details-marker {
		display: none;
	}
	.mode-caption {
		font-size: 0.7rem;
		font-weight: 400;
		letter-spacing: 0.05em;
		opacity: 0.7;
	}
	.mode-menu {
		position: absolute;
		top: calc(100% + 0.25rem);
		left: 0;
		z-index: 20;
		min-width: 18rem;
		padding: 0.5rem;
		border-radius: 0.5rem;
		background: var(--panel, #111);
		border: 1px solid color-mix(in srgb, var(--text) 16%, transparent);
	}
	.mode-card {
		display: flex;
		gap: 0.75rem;
		padding: 0.5rem;
		text-decoration: none;
		color: inherit;
	}
	.mode-card :global(.mode-thumbnail) {
		flex: none;
	}
	.mode-copy {
		display: grid;
		gap: 0.15rem;
	}
	.mode-gain {
		font-size: 0.8rem;
		opacity: 0.85;
	}
</style>
