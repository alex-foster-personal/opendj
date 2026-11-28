<script lang="ts">
	/**
	 * OJ minimised (OJ-MON16): just his animated glass, floating over the page. Click opens the
	 * chat popover; drag moves him (pointer capture, transform only, no reflow). A badge shows
	 * a held action (amber "!") or answers the DJ has not seen (a count). Motion follows
	 * ojMotionPolicy: still while a deck plays on /performance and under reduced motion.
	 */
	import { ojDrag } from '$lib/assistant/oj-drag';
	import type { OjPoint, OjRect } from '$lib/assistant/oj-place';
	import type { OjMotion } from './oj-motion-policy';
	import OjGlass from './OjGlass.svelte';

	let {
		rect,
		busy,
		held,
		unread,
		motion,
		onopen,
		onmove,
		ondrop
	}: {
		rect: OjRect;
		busy: boolean;
		held: number;
		unread: number;
		motion: OjMotion;
		onopen: () => void;
		onmove: (at: OjPoint) => void;
		ondrop: (at: OjPoint) => void;
	} = $props();

	/** The click that ends a drag is not an open. */
	let suppressClick = false;

	const label = $derived(
		held > 0
			? `OJ: ${held} action${held === 1 ? '' : 's'} waiting for your answer`
			: unread > 0
				? `OJ: ${unread} new answer${unread === 1 ? '' : 's'}`
				: busy
					? 'OJ is thinking'
					: 'Open OJ'
	);
	const badge = $derived(held > 0 ? '!' : unread > 0 ? String(Math.min(unread, 9)) : null);
</script>

<button
	type="button"
	class="oj-floating-icon"
	data-testid="oj-floating-icon"
	data-oj-held={held}
	data-oj-unread={unread}
	aria-label={label}
	title={label}
	style:width="{rect.w}px"
	style:height="{rect.h}px"
	style:transform="translate3d({rect.x}px, {rect.y}px, 0)"
	use:ojDrag={{
		origin: () => ({ x: rect.x, y: rect.y }),
		onmove,
		ondrop: (at) => {
			suppressClick = true;
			ondrop(at);
		}
	}}
	onclick={() => {
		if (suppressClick) {
			suppressClick = false;
			return;
		}
		onopen();
	}}
>
	<OjGlass
		size={Math.min(rect.w, rect.h) - 4}
		state={busy ? 'think' : 'idle'}
		bubbles={busy}
		policy={motion}
		sloshTarget="icon"
	/>
	{#if badge}
		<span class="badge" class:held={held > 0} aria-hidden="true">{badge}</span>
	{/if}
</button>

<style>
	.oj-floating-icon {
		position: fixed;
		left: 0;
		top: 0;
		z-index: 345;
		display: grid;
		place-items: center;
		padding: 0;
		border: 1px solid color-mix(in srgb, var(--fg) 18%, transparent);
		border-radius: 18px;
		background: color-mix(in srgb, var(--surface-raised) 88%, transparent);
		box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35);
		cursor: grab;
		touch-action: none;
		user-select: none;
	}
	.oj-floating-icon:active {
		cursor: grabbing;
	}
	.oj-floating-icon:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}
	.badge {
		position: absolute;
		top: -6px;
		right: -6px;
		min-width: 20px;
		height: 20px;
		padding: 0 5px;
		box-sizing: border-box;
		border-radius: 10px;
		background: var(--fg);
		color: var(--bg);
		font:
			700 12px/20px ui-sans-serif,
			system-ui,
			sans-serif;
		text-align: center;
	}
	.badge.held {
		background: var(--accent);
		color: #1a1206;
	}
</style>
