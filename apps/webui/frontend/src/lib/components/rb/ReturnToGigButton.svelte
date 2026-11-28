<script lang="ts">
	// GIGLEAVE-16473: the way back to a set left playing ("keep the set playing").
	import { goto } from '$app/navigation';
	import { GIG_RETURN_HREF, gigLeave } from '$lib/rb/gig-leave-guard.svelte';
	import { pushToast } from '$lib/stores.svelte';

	function returnToGig(): void {
		goto(GIG_RETURN_HREF).catch((error: unknown) =>
			pushToast(`Could not return to Gig: ${String(error)}`, 'error')
		);
	}
</script>

{#if gigLeave.kept_playing}
	<button
		class="return-to-gig"
		data-testid="return-to-gig"
		title="The set is still playing on Gig; go back to it (Esc)"
		onclick={returnToGig}>RETURN TO GIG</button
	>
{/if}

<style>
	.return-to-gig {
		padding: 2px 10px;
		border: 1px solid #1f9d55;
		border-radius: 2px;
		background: #1f9d55;
		color: #fff;
		font-size: var(--rb-fs-label);
		font-weight: 700;
		letter-spacing: 0.05em;
		line-height: 1.4;
		cursor: pointer;
	}
	.return-to-gig:hover {
		background: #23b562;
	}
</style>
