<script lang="ts">
	import { isInboxPlaylistId } from './inbox-id';
	import { paneTabTitle } from './pane-tab-title';

	let { playlistId, relatedActive }: { playlistId: string | null; relatedActive: boolean } =
		$props();
</script>

{#if isInboxPlaylistId(playlistId) && !relatedActive}
	<div class="inbox-explanation" data-testid="inbox-explanation">
		{paneTabTitle(playlistId, '', [])}
	</div>
{/if}

<style>
	.inbox-explanation {
		flex: none;
		padding: 3px 10px;
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-browser);
	}
</style>
