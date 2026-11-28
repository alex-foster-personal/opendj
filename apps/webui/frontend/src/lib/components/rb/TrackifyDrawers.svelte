<script lang="ts">
	// PLAY-16457: Play's hidden library drawers. The Library's own playlist
	// tree (PlaylistTree) slides in from the left, the chosen playlist's
	// tracks from the bottom (the same read model the feed uses), and the
	// player sits in what is left. Both stay hidden until the mouse moves,
	// which shows two hints; clicking the player hides both again. Nothing
	// here loads until a drawer first opens, so a listener who never opens
	// one pays nothing for it (PERFMODE-15).
	import '$lib/rb/theme.css';
	import TrackifyPlayer from '$lib/components/rb/TrackifyPlayer.svelte';
	import PlaylistTree from '$lib/components/rb/browser/PlaylistTree.svelte';
	import { listPlaylistsHydrated } from '$lib/rb/api-rb';
	import type { AutoPlayTrackRow } from '$lib/rb/auto-play-chain';
	import type { PlaylistNode } from '$lib/rb/library-types';
	import type { LastPlaylistPref } from '$lib/rb/prefs-types';
	import { uiPrefs } from '$lib/rb/prefs.svelte';
	import { pushToast } from '$lib/rb/performance-ipc.svelte';
	import {
		enqueueTrackifyRow,
		requestTrackifyPlayNow,
		trackifyQueueView
	} from '$lib/rb/trackify-autoplay.svelte';
	import { fetchTrackifyViewRows } from '$lib/rb/trackify-feed';
	import { selectTrackifyFeedScope } from '$lib/rb/trackify-feed.svelte';

	/** How long the two hints stay after the mouse stops. */
	const TRACKIFY_HINT_IDLE_MS = 2500;

	let playlistsOpen = $state(false);
	let tracksOpen = $state(false);
	let hintsVisible = $state(false);
	let hintTimer: ReturnType<typeof setTimeout> | null = null;

	let nodes = $state<PlaylistNode[]>([]);
	let playlistsLoading = $state(false);
	let playlistsError = $state<string | null>(null);
	let playlistsLoaded = false;

	let browsed = $state<LastPlaylistPref | null>(uiPrefs.last_playlist);
	let browsedRows = $state<AutoPlayTrackRow[]>([]);
	let tracksLoading = $state(false);
	let tracksError = $state<string | null>(null);
	let browseToken = 0;

	const browsedName = $derived(
		browsed === null || browsed.kind === 'all_tracks' ? 'All Tracks' : browsed.name
	);
	const queuedIds = $derived(new Set(trackifyQueueView.queue.map((row) => row.stable_id)));

	function _reason(error: unknown): string {
		return error instanceof Error ? error.message : String(error);
	}

	function showHints(): void {
		hintsVisible = true;
		if (hintTimer !== null) clearTimeout(hintTimer);
		hintTimer = setTimeout(() => {
			hintsVisible = false;
		}, TRACKIFY_HINT_IDLE_MS);
	}

	async function _loadPlaylists(): Promise<void> {
		if (playlistsLoaded) return;
		playlistsLoaded = true;
		playlistsLoading = true;
		try {
			const lists = await listPlaylistsHydrated({ fast: true });
			nodes = lists.map((p): PlaylistNode => ({
				playlist_id: p.playlist_id,
				name: p.name,
				track_count: p.track_count,
				broken_count: 0,
				kind: 'playlist',
				updated_at: p.updated_at,
				children: []
			}));
			playlistsError = null;
		} catch (error) {
			playlistsLoaded = false;
			playlistsError = `could not load playlists (${_reason(error)})`;
		} finally {
			playlistsLoading = false;
		}
	}

	async function _browse(pref: LastPlaylistPref | null): Promise<void> {
		browsed = pref;
		tracksOpen = true;
		const token = ++browseToken;
		tracksLoading = true;
		tracksError = null;
		try {
			const rows = await fetchTrackifyViewRows(pref);
			if (token !== browseToken) return;
			browsedRows = rows;
		} catch (error) {
			if (token !== browseToken) return;
			browsedRows = [];
			tracksError = `could not load tracks (${_reason(error)})`;
		} finally {
			if (token === browseToken) tracksLoading = false;
		}
	}

	export function openPlaylists(): void {
		playlistsOpen = true;
		void _loadPlaylists();
	}

	export function openTracks(): void {
		if (browsedRows.length === 0 && !tracksLoading) void _browse(browsed);
		tracksOpen = true;
	}

	function selectPlaylist(node: PlaylistNode): void {
		if (node.kind === 'all_tracks') {
			void _browse({ playlist_id: 'all', name: 'All Tracks', kind: 'all_tracks' });
		} else if (node.kind === 'playlist') {
			void _browse({ playlist_id: node.playlist_id, name: node.name, kind: 'playlist' });
		} else {
			pushToast(
				`Play does not play ${node.kind.replace('_', ' ')} lists yet: pick a playlist`,
				'info'
			);
		}
	}

	async function playRow(row: AutoPlayTrackRow): Promise<void> {
		try {
			// The picked playlist becomes the feed, so what follows comes from it.
			await selectTrackifyFeedScope(browsed);
			requestTrackifyPlayNow(row.stable_id);
		} catch (error) {
			pushToast(`Trackify: could not play that track (${_reason(error)})`, 'error');
		}
	}

	function queueRow(row: AutoPlayTrackRow): void {
		try {
			enqueueTrackifyRow(row);
		} catch (error) {
			pushToast(`Trackify: could not queue that track (${_reason(error)})`, 'error');
		}
	}

	function onPlayerClick(event: MouseEvent): void {
		const target = event.target as Element | null;
		if (target?.closest('button, a, input, [role="slider"]')) return;
		playlistsOpen = false;
		tracksOpen = false;
	}

	$effect(() => () => {
		if (hintTimer !== null) clearTimeout(hintTimer);
	});
</script>

<!-- svelte-ignore a11y_no_static_element_interactions (pointer movement only reveals the hints; both are real buttons) -->
<div
	class="perf-root trackify-shell"
	class:playlists-open={playlistsOpen}
	class:tracks-open={tracksOpen}
	onpointermove={showHints}
	data-testid="trackify-shell"
>
	{#if playlistsOpen}
		<aside class="drawer playlists" data-testid="trackify-playlists-drawer">
			<PlaylistTree
				{nodes}
				{playlistsLoading}
				{playlistsError}
				hiddenBrokenPlaylistCount={0}
				allTracksCount={null}
				allTracksBrokenCount={null}
				allTracksError={null}
				allTracksAvailability={null}
				selectedId={browsed?.playlist_id ?? null}
				trackSelectedId={null}
				onselect={selectPlaylist}
			/>
		</aside>
	{:else if hintsVisible}
		<button
			type="button"
			class="hint left"
			onclick={openPlaylists}
			title="Show your playlists"
			data-testid="trackify-hint-playlists"
		>
			<svg viewBox="0 0 24 24" aria-hidden="true" class="chev"
				><path d="M15 6l-6 6 6 6" fill="none" stroke="currentColor" stroke-width="2" /></svg
			> Playlists
		</button>
	{/if}

	<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
	<div class="player-slot" onclick={onPlayerClick} data-testid="trackify-player-slot">
		<TrackifyPlayer />
	</div>

	{#if tracksOpen}
		<section class="drawer tracks" data-testid="trackify-tracks-drawer">
			<header>
				<h2 title="The playlist these tracks come from">{browsedName}</h2>
				<span class="count" title="Tracks in this playlist">{browsedRows.length}</span>
			</header>
			{#if tracksLoading}
				<p class="state">Loading tracks...</p>
			{:else if tracksError !== null}
				<p class="state failed">{tracksError}</p>
			{:else if browsedRows.length === 0}
				<p class="state">No tracks here</p>
			{:else}
				<ol class="rows">
					{#each browsedRows as row (row.stable_id)}
						<li
							class:missing={!row.file_exists}
							data-testid="trackify-track-row"
							data-stable-id={row.stable_id}
						>
							<button
								type="button"
								class="pick"
								disabled={!row.file_exists}
								onclick={() => void playRow(row)}
								title={row.file_exists
									? 'Play this track now'
									: 'No audio file on disk - cannot play'}
							>
								<span class="t">{row.title ?? row.stable_id}</span>
								<span class="a">{row.artist ?? ''}</span>
								<span class="n" title="Track tempo in beats per minute, from the library">
									{row.bpm !== null ? row.bpm.toFixed(1) : ''}
								</span>
								<span class="n" title="Track key in Camelot notation, from the library"
									>{row.key ?? ''}</span
								>
							</button>
							<button
								type="button"
								class="enqueue"
								disabled={!row.file_exists || queuedIds.has(row.stable_id)}
								onclick={() => queueRow(row)}
								title={queuedIds.has(row.stable_id)
									? 'Already in your queue'
									: 'Add to your queue (plays next)'}
								aria-label="Add to queue"
								data-testid="trackify-enqueue">+</button
							>
						</li>
					{/each}
				</ol>
			{/if}
		</section>
	{:else if hintsVisible}
		<button
			type="button"
			class="hint bottom"
			onclick={openTracks}
			title="Show the tracks of {browsedName}"
			data-testid="trackify-hint-tracks"
		>
			Tracks <span aria-hidden="true">⌃</span>
		</button>
	{/if}
</div>

<style>
	.trackify-shell {
		position: relative;
		box-sizing: border-box;
		height: 100%;
		min-height: 100vh;
		display: grid;
		grid-template-columns: 0 minmax(0, 1fr);
		grid-template-rows: minmax(0, 1fr) 0;
		grid-template-areas: 'left player' 'left tracks';
		background: var(--rb-bg);
		color: var(--rb-text);
		font-family: var(--rb-font);
		overflow: hidden;
	}
	.trackify-shell.playlists-open {
		grid-template-columns: minmax(14rem, 18rem) minmax(0, 1fr);
	}
	.trackify-shell.tracks-open {
		grid-template-rows: minmax(0, 1fr) minmax(10rem, 45vh);
	}
	.player-slot {
		grid-area: player;
		min-height: 0;
		overflow: auto;
	}
	.player-slot :global(.trackify-player) {
		min-height: 100%;
	}
	.drawer {
		min-height: 0;
		overflow: auto;
		background: var(--rb-panel);
		border-color: var(--rb-border);
		border-style: solid;
		border-width: 0;
	}
	.drawer.playlists {
		grid-area: left;
		border-right-width: 1px;
	}
	.drawer.tracks {
		grid-area: tracks;
		border-top-width: 1px;
		display: flex;
		flex-direction: column;
	}
	.drawer.tracks header {
		display: flex;
		align-items: baseline;
		gap: 0.6rem;
		padding: 0.6rem 1rem 0.4rem;
	}
	.drawer.tracks h2 {
		margin: 0;
		font-size: 1rem;
	}
	.count,
	.state {
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
	}
	.state {
		padding: 0 1rem;
	}
	.state.failed {
		color: var(--rb-warn-text);
	}
	.rows {
		list-style: none;
		margin: 0;
		padding: 0 0.5rem 0.5rem;
		overflow-y: auto;
	}
	.rows li {
		display: flex;
		align-items: center;
		border-bottom: 1px solid var(--rb-border);
	}
	.rows li.missing {
		opacity: 0.45;
	}
	.pick {
		flex: 1;
		min-width: 0;
		display: grid;
		grid-template-columns: minmax(0, 1.4fr) minmax(0, 1fr) 4rem 3rem;
		gap: 0.6rem;
		padding: 0.35rem 0.5rem;
		border: none;
		background: none;
		color: var(--rb-text);
		font: inherit;
		font-size: var(--rb-fs-browser);
		text-align: left;
		cursor: pointer;
	}
	.pick:hover:not(:disabled),
	.enqueue:hover:not(:disabled) {
		background: var(--rb-panel-raised);
	}
	.pick:disabled,
	.enqueue:disabled {
		cursor: not-allowed;
	}
	.pick .t,
	.pick .a {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.pick .a,
	.pick .n {
		color: var(--rb-text-dim);
		font-variant-numeric: tabular-nums;
	}
	.enqueue {
		width: 2rem;
		border: none;
		background: none;
		color: var(--rb-text-dim);
		font: inherit;
		cursor: pointer;
	}
	.hint {
		position: absolute;
		z-index: 2;
		padding: 0.4rem 0.8rem;
		border: 1px solid var(--rb-border);
		border-radius: 999px;
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		font: inherit;
		font-size: var(--rb-fs-label);
		cursor: pointer;
	}
	.hint.left {
		left: 0.75rem;
		top: 50%;
		transform: translateY(-50%);
	}
	.hint.bottom {
		bottom: 0.75rem;
		left: 50%;
		transform: translateX(-50%);
	}
	.hint:focus-visible,
	.pick:focus-visible,
	.enqueue:focus-visible {
		outline: 2px solid var(--rb-accent-glow);
		outline-offset: 2px;
	}
	.hint .chev {
		width: 0.9em;
		height: 0.9em;
		vertical-align: -0.1em;
	}
</style>
