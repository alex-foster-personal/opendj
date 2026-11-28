<script lang="ts">
	import { fade } from 'svelte/transition';
	import LaunchGlass from './LaunchGlass.svelte';
	import { bootGlassPendingLabels, launch } from './launch-state.svelte';
	import { bootGlassLevel, MILESTONE_LABELS, POST_LIFT_MILESTONES } from './launch-progress';

	/**
	 * The small glass after the launch screen lifts: it keeps filling until the
	 * full library, the sampler (when one is open) and OJ are in, shows full for
	 * a second and fades. Hover or focus lists what is still loading in plain
	 * words. Agents read the same thing from the UI mirror's `loading_glass`.
	 */
	const visible = $derived(launch.enabled && launch.lifted && launch.glassVisible);
	const level = $derived(bootGlassLevel(launch.milestones));
	const pending = $derived(bootGlassPendingLabels());
	const lines = $derived(
		POST_LIFT_MILESTONES.filter((id) => launch.milestones[id] !== 'not_needed').map(
			(id) => `${MILESTONE_LABELS[id]}: ${launch.milestones[id] === 'done' ? 'ready' : 'loading'}`
		)
	);
	const label = $derived(
		pending.length === 0 ? 'Everything is loaded' : `Still loading: ${pending.join(', ')}`
	);
</script>

{#if visible}
	<div
		class="boot-glass"
		out:fade={{ duration: 400 }}
		data-testid="boot-glass"
		data-level={level.toFixed(3)}
	>
		<button
			type="button"
			class="boot-glass-button"
			aria-label={label}
			aria-describedby="boot-glass-list"
		>
			<LaunchGlass {level} size={22} />
		</button>
		<ul class="boot-glass-list" id="boot-glass-list" role="tooltip">
			{#each lines as line (line)}
				<li>{line}</li>
			{/each}
		</ul>
	</div>
{/if}

<style>
	.boot-glass {
		position: fixed;
		/* Above the bottom-right chat and help buttons, which cover the corner itself. */
		right: 14px;
		bottom: 74px;
		z-index: 19980;
		color: var(--fg, #f4efe9);
	}
	.boot-glass-button {
		display: grid;
		place-items: center;
		width: 30px;
		height: 30px;
		padding: 0;
		border: 1px solid var(--border, #3a3330);
		border-radius: 50%;
		background: var(--surface, #141110);
		color: inherit;
		cursor: default;
	}
	.boot-glass-list {
		position: absolute;
		right: 0;
		bottom: 36px;
		margin: 0;
		padding: 0.4rem 0.6rem;
		list-style: none;
		white-space: nowrap;
		font-size: 0.75rem;
		background: var(--surface, #141110);
		border: 1px solid var(--border, #3a3330);
		border-radius: 6px;
		opacity: 0;
		pointer-events: none;
		transition: opacity 120ms ease-out;
	}
	.boot-glass:hover .boot-glass-list,
	.boot-glass:focus-within .boot-glass-list {
		opacity: 1;
	}
</style>
