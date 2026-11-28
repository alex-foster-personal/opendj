<script lang="ts">
	import { onMount } from 'svelte';
	import { waitForEngineFlavor } from '$lib/setup/first-run';
	import { getSetupStatus, type SetupStatus } from '$lib/setup/setup-api';
	import { isHotkeysOverlayOpen } from './hotkeys-overlay.svelte';
	import { hotkeysHintSeen, markHotkeysHintSeen, shouldShowHotkeysHint } from './hotkeys-hint';

	let status = $state<SetupStatus | null>(null);
	let seen = $state(true);
	const visible = $derived(shouldShowHotkeysHint(status, seen));

	function dismiss(): void {
		markHotkeysHintSeen();
		seen = true;
	}

	$effect(() => {
		if (isHotkeysOverlayOpen() && visible) dismiss();
	});

	onMount(() => {
		seen = hotkeysHintSeen();
		if (seen) return;
		const controller = new AbortController();
		let active = true;
		let timer: ReturnType<typeof setTimeout> | undefined;
		void (async () => {
			try {
				if ((await waitForEngineFlavor()) !== 'engine' || !active) return;
				timer = setTimeout(() => controller.abort(), 5_000);
				const result = await getSetupStatus(controller.signal);
				if (active && !controller.signal.aborted) status = result;
			} catch (error) {
				if (active) console.error('[hotkeys-hint] setup check failed', error);
			} finally {
				clearTimeout(timer);
			}
		})();
		return () => {
			active = false;
			clearTimeout(timer);
			controller.abort();
		};
	});
</script>

{#if visible}
	<section class="hotkeys-hint" aria-label="Keyboard shortcuts hint" data-testid="hotkeys-hint">
		<span>Press <kbd>?</kbd> for shortcuts, <kbd>Space</kbd> plays</span>
		<button type="button" onclick={dismiss}>Dismiss</button>
	</section>
{/if}

<style>
	.hotkeys-hint {
		position: fixed;
		left: 12px;
		bottom: 12px;
		z-index: 35;
		display: flex;
		align-items: center;
		flex-wrap: wrap;
		gap: 8px;
		box-sizing: border-box;
		max-width: calc(100vw - 24px);
		padding: 8px 12px;
		border: 1px solid var(--rb-border);
		border-radius: 4px;
		background: var(--rb-panel);
		color: var(--rb-text);
		font-size: var(--rb-fs-label);
		line-height: 18px;
	}

	kbd {
		font: inherit;
		font-weight: bold;
	}

	button {
		padding: 2px 8px;
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		font: inherit;
		cursor: pointer;
	}
</style>
