<script lang="ts">
	/**
	 * OJ-9477: the top bar's OJ button. Toggles the agent sidebar (AgentSidebarMount)
	 * through the `oj_toggle` performance command, so a click and an agent take one
	 * path. Renders whenever the `assistant.sidebar` flag is on, configured or
	 * not (#16209): with no model set up, OJ opens on his keyless notice. The glyph is OJ himself (design A),
	 * held still so the top bar never animates while a set plays.
	 */
	import OjGlass from '$lib/components/assistant/OjGlass.svelte';
	import { assistantSidebarEnabled } from '$lib/assistant/sidebar-flag';
	import { ojSidebar } from '$lib/assistant/oj-sidebar.svelte';
	import { ojTopBarButtonVisible } from '$lib/assistant/oj-sidebar-toggle';
	import { topbarSelectorNode } from './topbar-selector-node';

	let {
		ontoggle,
		isEnabled = assistantSidebarEnabled
	}: { ontoggle: () => void; isEnabled?: () => boolean } = $props();

	const enabled = $derived(isEnabled());
	const OJ_TOPBAR_STILL = { idleGestures: false, bubbles: false, fillMode: 'static' } as const;
	const visible = $derived(ojTopBarButtonVisible(enabled));
</script>

{#if visible}
	<button
		type="button"
		class="oj-topbar-button"
		data-testid="oj-topbar-button"
		use:topbarSelectorNode={{ name: 'oj', disabled: false }}
		aria-label="Toggle OJ chat"
		aria-pressed={ojSidebar.open}
		title="Toggle OJ chat"
		onclick={ontoggle}
	>
		<span class="oj-topbar-glass" aria-hidden="true">
			<OjGlass size={24} policy={OJ_TOPBAR_STILL} />
		</span>
	</button>
{/if}

<style>
	.oj-topbar-button {
		display: inline-grid;
		place-items: center;
		width: 1.75rem;
		height: 1.75rem;
		padding: 0;
		border: 1px solid var(--border);
		border-radius: 6px;
		background: var(--surface-raised);
		color: var(--muted);
		cursor: pointer;
		flex: none;
	}
	.oj-topbar-button:hover,
	.oj-topbar-button:focus-visible,
	.oj-topbar-button[aria-pressed='true'] {
		color: var(--fg);
	}
	.oj-topbar-glass {
		display: contents;
	}
</style>
