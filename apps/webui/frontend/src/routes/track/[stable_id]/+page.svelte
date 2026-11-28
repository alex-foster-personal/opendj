<script lang="ts">
	import { page } from '$app/stores';
	import { onMount } from 'svelte';
	import { openStage } from '$lib/lyrics/stage-store.svelte';
	import TrackDetail from '$lib/components/track/TrackDetail.svelte';

	const stableId = $derived($page.params.stable_id ?? null);

	onMount(() => {
		if (stableId !== null && new URLSearchParams(location.search).get('stage') === '1') {
			openStage(stableId);
		}
	});
</script>

<a href="/">&larr; back to library</a>
{#if stableId === null}
	<p class="load-error" role="alert">No track id in the address.</p>
{:else}
	{#key stableId}<TrackDetail {stableId} />{/key}
{/if}

<style>
	.load-error {
		color: var(--danger);
	}
</style>
