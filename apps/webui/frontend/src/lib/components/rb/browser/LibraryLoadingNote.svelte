<script lang="ts">
	// #15949: after a start the first rows paint long before the whole library index
	// lands; this says the list is still incomplete while the boot index walk runs.
	import {
		libraryBootProgress,
		showsLibraryLoadingNote
	} from '$lib/rb/library-boot-progress.svelte';
</script>

{#if showsLibraryLoadingNote(libraryBootProgress.phase)}
	<span class="library-loading-note" data-testid="library-loading-note" aria-live="polite"
		>Loading the rest of your library</span
	>
{/if}

<style>
	.library-loading-note {
		color: var(--rb-text-dim);
		font-size: 11px;
		white-space: nowrap;
	}
</style>
