<script lang="ts">
	/**
	 * A11Y-16129: the first Tab stop on /performance (WCAG 2.4.1 Bypass Blocks).
	 * Visually hidden until focused; Enter (or a click) moves focus to the
	 * selected library row, or to the library search box when no row is selected.
	 */
	function skipToLibrary(event: MouseEvent): void {
		event.preventDefault();
		const root = (event.currentTarget as HTMLElement).closest('.perf-root') ?? document;
		const target =
			root.querySelector<HTMLElement>('[data-testid="track-row"][aria-selected="true"]') ??
			root.querySelector<HTMLElement>('.rb-search input');
		target?.focus();
	}
</script>

<a class="skip-link" href="#perf-library" data-testid="skip-to-library" onclick={skipToLibrary}>
	Skip to library
</a>

<style>
	/* Out of the .perf-root grid flow (absolute), and clipped to nothing until focused. */
	.skip-link {
		position: absolute;
		top: 4px;
		left: 4px;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
	}
	.skip-link:focus {
		z-index: 1000;
		width: auto;
		height: auto;
		padding: 4px 10px;
		clip-path: none;
		background: var(--rb-panel-raised, #222);
		color: var(--rb-text, #fff);
		outline: 2px solid var(--rb-focus-ring);
		outline-offset: 2px;
		text-decoration: none;
	}
</style>
