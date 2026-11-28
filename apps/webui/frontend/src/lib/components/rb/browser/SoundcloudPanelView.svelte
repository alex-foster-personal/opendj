<script lang="ts">
	// SC-16800: the SoundCloud source in the tree slot. Stateless: it renders the
	// user's SoundCloud tracks (or why there are none and what to press) from props
	// and never fetches. SoundcloudSourcePanel.svelte is the wrapper that loads them.
	import {
		playsLabel,
		type SoundcloudMode,
		type SoundcloudTracks
	} from '$lib/soundcloud/soundcloud-api';

	let {
		mode,
		who,
		list,
		loading,
		error,
		hasWindow,
		oncollection,
		onrefresh,
		onsignin,
		onreadwindow,
		onopen
	}: {
		/** What to show: the API list, or set up / sign in; null before the first status. */
		mode: SoundcloudMode | null;
		/** The signed-in SoundCloud name, when known. */
		who: string | null;
		list: SoundcloudTracks | null;
		loading: boolean;
		error: string | null;
		/** True inside the Electron app, which has the SoundCloud window. */
		hasWindow: boolean;
		oncollection: () => void;
		onrefresh: () => void;
		onsignin: () => void;
		onreadwindow: () => void;
		/** A link was clicked: open it outside the app. */
		onopen: (url: string) => void;
	} = $props();

	function open(url: string, event: MouseEvent): void {
		event.preventDefault();
		onopen(url);
	}
</script>

<div class="sc-source" data-testid="soundcloud-panel">
	<div class="source-header">
		<button class="link-btn" onclick={oncollection}>Collection</button>
		<span class="sc-mark">SoundCloud</span>
		{#if who !== null}<span class="who" data-testid="soundcloud-who">{who}</span>{/if}
		<button class="link-btn refresh" onclick={onrefresh} disabled={loading}>Refresh</button>
	</div>
	{#if mode !== null && mode.kind !== 'api'}
		<div class="setup" data-testid="soundcloud-setup">
			{#if mode.kind === 'set-up'}
				{@const registrationUrl = mode.registrationUrl}
				<p class="status">
					The SoundCloud API app is not set up on this machine (missing {mode.missing.join(', ')}).
				</p>
				<button
					class="link-btn"
					data-testid="soundcloud-register"
					onclick={(e) => open(registrationUrl, e)}>Register the app (needs Artist Pro)</button
				>
			{:else}
				<p class="status">Not signed in to SoundCloud.</p>
				<button class="link-btn" data-testid="soundcloud-sign-in" onclick={onsignin}>Sign in</button
				>
			{/if}
			{#if hasWindow}
				<button class="link-btn" data-testid="soundcloud-read-window" onclick={onreadwindow}
					>Read my tracks from the SoundCloud window</button
				>
			{/if}
		</div>
	{/if}
	{#if loading}
		<p class="status" role="status">Loading SoundCloud...</p>
	{:else if error !== null}
		<p class="status error" role="alert" data-testid="soundcloud-error">{error}</p>
	{:else if list !== null && list.tracks.length === 0}
		<p class="status" role="status">No tracks on SoundCloud yet.</p>
	{:else if list !== null}
		<ul class="tracks" data-testid="soundcloud-tracks" data-source={list.source}>
			{#each list.tracks as row (row.permalink_url)}
				<li class="track" data-testid="soundcloud-track">
					<a
						class="title"
						href={row.permalink_url}
						title={row.permalink_url}
						onclick={(e) => open(row.permalink_url, e)}>{row.title}</a
					>
					<span class="meta">
						{#if row.sharing === 'private'}<span class="private" title="Private on SoundCloud"
								>private</span
							>{/if}
						<span class="plays" title="Plays">{playsLabel(row.playback_count)} plays</span>
						{#if row.favoritings_count !== null}<span title="Likes"
								>{playsLabel(row.favoritings_count)} likes</span
							>{/if}
						{#if row.created_at !== null}<span>{row.created_at.slice(0, 10)}</span>{/if}
					</span>
				</li>
			{/each}
		</ul>
		{#if list.more}<p class="status">Showing the newest {list.tracks.length}.</p>{/if}
	{/if}
</div>

<style>
	.sc-source {
		display: flex;
		flex-direction: column;
		min-height: 0;
		height: 100%;
		background: var(--rb-panel);
		color: var(--rb-text);
		font-size: var(--rb-fs-label);
	}
	.source-header {
		display: flex;
		align-items: center;
		gap: 6px;
		min-height: 24px;
		padding: 0 6px;
		border-bottom: 1px solid var(--rb-border);
	}
	.sc-mark {
		font-weight: 600;
	}
	.who {
		color: var(--rb-text-dim);
	}
	.refresh {
		margin-left: auto;
	}
	.link-btn {
		border: 0;
		padding: 0;
		background: transparent;
		color: var(--rb-accent);
		font: inherit;
		cursor: pointer;
		text-align: left;
	}
	.link-btn:disabled {
		opacity: 0.45;
		cursor: default;
	}
	.setup {
		display: flex;
		flex-direction: column;
		gap: 4px;
		padding: 6px;
		border-bottom: 1px solid var(--rb-border);
	}
	.status {
		margin: 0;
		padding: 6px;
		color: var(--rb-text-dim);
	}
	.setup .status {
		padding: 0;
	}
	.status.error {
		color: var(--rb-danger, #d0342c);
	}
	.tracks {
		flex: 1;
		min-height: 0;
		margin: 0;
		padding: 0;
		list-style: none;
		overflow-y: auto;
	}
	.track {
		display: flex;
		flex-direction: column;
		gap: 1px;
		padding: 4px 6px;
		border-bottom: 1px solid var(--rb-border);
	}
	.title {
		color: var(--rb-text);
		text-decoration: none;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.title:hover {
		color: var(--rb-accent);
	}
	.meta {
		display: flex;
		gap: 8px;
		color: var(--rb-text-dim);
		font-variant-numeric: tabular-nums;
	}
	.private {
		color: var(--rb-accent);
	}
</style>
