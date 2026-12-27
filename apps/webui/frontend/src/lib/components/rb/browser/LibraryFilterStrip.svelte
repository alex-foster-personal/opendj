<script lang="ts">
	// PVPIN-06: the library toolbar's filters in one row. Narrow and faded at rest; hover or
	// keyboard focus widens it to show every filter.
	import type { Snippet } from 'svelte';

	let { children }: { children: Snippet } = $props();
</script>

<div class="library-filter-strip" role="group" aria-label="Library filters">
	{@render children()}
</div>

<style>
	.library-filter-strip {
		display: flex;
		align-items: center;
		gap: 8px;
		flex: 0 1 auto;
		min-width: 176px;
		max-width: 220px;
		overflow: hidden;
		white-space: nowrap;
		mask-image: linear-gradient(90deg, #000 0%, #000 calc(100% - 24px), transparent 100%);
		transition: max-width 180ms ease;
	}
	.library-filter-strip:hover,
	.library-filter-strip:focus-within {
		max-width: min(80vw, 900px);
		mask-image: none;
		/* Widened to show every filter: the search box gives up the room, not this strip. */
		flex-shrink: 0;
	}
	.library-filter-strip > :global(*) {
		flex: none;
	}
	@media (prefers-reduced-motion: reduce) {
		.library-filter-strip {
			transition: none;
		}
	}
</style>
