<script lang="ts">
	/**
	 * ARTTHUMB-8728d: every playlist as a card (232 px art, name, track count),
	 * Spotify's "Public Playlists" grid. A lazy route, charged to its own
	 * playlists-grid bundle bucket. Agent parity: GET /api/v1/playlists plus
	 * GET /api/v1/playlists/{id}/thumbnail?size=232 (opendj playlist thumbnail).
	 */
	import { onMount } from 'svelte';
	import PlaylistsGridBrowser from '$lib/components/rb/browser/PlaylistsGridBrowser.svelte';
	import { listPlaylists, type PlaylistSummary } from '$lib/api';
	import { subscribeKind, subscribeResync } from '$lib/api/events-bus';
	import { artThumbnailsAvailable } from '$lib/rb/library-sidebar-art.svelte';
	import { coalesce } from '$lib/rb/coalesce';
	import { playlistGridSummary } from '$lib/shell/admin-empty-states';

	let playlists = $state<PlaylistSummary[] | null>(null);
	let loadError = $state<string | null>(null);

	async function refreshPlaylists(): Promise<void> {
		try {
			playlists = await listPlaylists();
			loadError = null;
		} catch (err: unknown) {
			loadError = err instanceof Error ? err.message : String(err);
		}
	}

	const requestRefresh = coalesce(refreshPlaylists);

	onMount(() => {
		void requestRefresh();
		const unkind = subscribeKind('playlists', () => void requestRefresh());
		const unresync = subscribeResync(() => void requestRefresh());
		return () => {
			unkind();
			unresync();
		};
	});
</script>

<svelte:head><title>Playlists - Open DJ</title></svelte:head>

<main class="playlists-grid-page" data-testid="playlists-grid-page">
	<header class="admin-page-head">
		<div>
			<h2 title="Every playlist as a card with its art">Playlists</h2>
			<p class="admin-lede">
				Every playlist as a cover card. Click one to open it.
				{#if playlists}<span data-testid="playlist-grid-count"
						>{playlistGridSummary(playlists)}.</span
					>{/if}
			</p>
		</div>
	</header>
	<PlaylistsGridBrowser artThumbnailsOn={artThumbnailsAvailable()} {playlists} {loadError} />
</main>

<style>
	.playlists-grid-page {
		color: var(--rb-text);
	}
</style>
