<!--
	ONBOARD-17120: the single "Get the free starter pack" button.
	Endpoints: GET /api/v1/setup/starter-pack, POST /api/v1/setup/starter-pack/install,
	GET /api/v1/jobs/{id}. CLI twin: opendj starter-pack install.
-->
<script lang="ts">
	import { onMount } from 'svelte';
	import { starterPack } from '$lib/setup/starter-pack.svelte';

	onMount(() => void starterPack.refresh());

	const status = $derived(starterPack.status);
	const job = $derived(starterPack.job);
	const pack = $derived(status?.pack ?? null);
	const failed = $derived(job !== null && job.status === 'failed');
	const sizeMb = $derived(pack ? Math.round(pack.total_bytes / 1_000_000) : null);
</script>

<!-- A 404 manifest means no pack is published yet: show nothing rather than a false "offline". -->
{#if status?.state !== 'not_published'}
	<section class="starter-pack" data-agent-starter-pack-state={status?.state ?? 'loading'}>
		<h4>No music yet? Try the free starter pack</h4>
		{#if status === null}
			<p class="muted">{starterPack.loadError ?? 'Checking for the starter pack...'}</p>
		{:else if status.state === 'offline' || status.state === 'unavailable'}
			<p class="warning" role="status">
				The starter pack cannot be reached right now ({status.message}). Check your internet
				connection and try again.
			</p>
			<button type="button" class="secondary" onclick={() => void starterPack.refresh()}
				>Try again</button
			>
		{:else if pack !== null}
			<p>
				{pack.name}: {pack.tracks.length} tracks{sizeMb !== null ? `, about ${sizeMb} MB` : ''},
				already analysed, so they are ready to play the moment they land.
			</p>
			{#if status.state === 'installed' && status.installed}
				<p role="status" data-agent-starter-pack-installed={status.installed.playlist_id}>
					Installed: {status.installed.tracks} tracks in the playlist
					<strong>{status.installed.playlist_name}</strong>. Load one on a deck to start.
				</p>
			{:else}
				<button
					type="button"
					data-agent-endpoint="POST /api/v1/setup/starter-pack/install"
					onclick={() => void starterPack.install()}
					disabled={starterPack.busy}
					aria-busy={starterPack.busy}
				>
					Get the free starter pack
				</button>
			{/if}
			{#if job !== null && starterPack.busy}
				<progress max="1" value={job.progress} aria-label="Starter pack download"></progress>
				<p class="muted">{job.message ?? 'Starting...'}</p>
			{/if}
			{#if failed && job !== null}
				<p class="warning" role="alert">
					The download stopped: {job.error ?? job.message}. Press the button again to resume where
					it left off.
				</p>
			{/if}
			<details>
				<summary>Licences and credits</summary>
				<ul>
					{#each pack.tracks as track (track.id)}
						<li>
							{track.artist} - {track.title}.
							<a href={track.licence_url} target="_blank" rel="noreferrer">{track.licence}</a>.
							{track.attribution}
							<a href={track.source_url} target="_blank" rel="noreferrer">Source</a>
						</li>
					{/each}
				</ul>
			</details>
		{/if}
	</section>
{/if}

<style>
	.starter-pack {
		margin-top: 1rem;
		padding: 0.75rem 1rem;
		border: 1px solid var(--border, rgba(255, 255, 255, 0.15));
		border-radius: 8px;
	}
	progress {
		width: 100%;
	}
	.muted {
		opacity: 0.7;
	}
</style>
