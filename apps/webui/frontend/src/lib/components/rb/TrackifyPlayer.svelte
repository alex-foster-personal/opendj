<script lang="ts">
	// PERFMODE-15 / TRACKIFY-UI-01: Trackify's listening view. One deck, a
	// position bar and no waveform painting, drawn in the same .perf-root
	// palette as Gig and the Library Crate Desk rather than unstyled defaults.
	// Palette is scoped under .perf-root (theme.css); never touch :root.
	import '$lib/rb/theme.css';
	import PositionBar from '$lib/components/rb/PositionBar.svelte';
	import { artworkUrl } from '$lib/rb/artwork-url';
	import { coverFailed, coverLoaded, coverSrc, coverVisible } from '$lib/rb/artwork-cover.svelte';
	import {
		playerDeckPositionMs,
		readPlayerDeck,
		setPlayerPlaying
	} from '$lib/player/player-deck.svelte';
	import { pushToast } from '$lib/rb/performance-ipc.svelte';
	import {
		removeFromTrackifyQueue,
		requestTrackifyPrevious,
		requestTrackifySkipNext,
		setTrackifyShuffleMode,
		trackifyQueueView
	} from '$lib/rb/trackify-autoplay.svelte';
	import { formatMsAsClock } from '$lib/rb/unexpected-pause';
	import type { TrackifyShuffleMode } from '$lib/rb/trackify-queue';
	import {
		TRACKIFY_NEXT_PATH,
		TRACKIFY_PAUSE_PATH,
		TRACKIFY_PLAY_PATH,
		TRACKIFY_PREVIOUS_PATH,
		TRACKIFY_SHUFFLE_PATH,
		TRACKIFY_SPARKLE_PATH
	} from '$lib/rb/trackify-icons';

	// PERFMODE-16543: the shared light player, never a Gig deck.
	const deck = $derived(readPlayerDeck());
	const positionMs = $derived(playerDeckPositionMs());
	const loaded = $derived(deck.stable_id !== null);
	const playTitle = $derived(
		!loaded
			? 'no track loaded - nothing to play'
			: deck.loading
				? 'Loading'
				: deck.playing
					? 'Pause'
					: 'Play'
	);

	// The artwork route 404s when a track has none; the slate stays, never a
	// fabricated cover; the shared cover retry (LIBM-185) tries again later.

	async function togglePlay(): Promise<void> {
		if (deck.stable_id === null || deck.loading) return;
		try {
			await setPlayerPlaying(!deck.playing);
		} catch (error) {
			const reason = error instanceof Error ? error.message : String(error);
			pushToast(`Player: could not ${deck.playing ? 'pause' : 'play'} (${reason})`, 'error');
		}
	}

	function skipNext(): void {
		requestTrackifySkipNext();
	}

	function skipPrevious(): void {
		requestTrackifyPrevious().catch((error: unknown) => {
			const reason = error instanceof Error ? error.message : String(error);
			pushToast(`Trackify: could not go back (${reason})`, 'error');
		});
	}

	// PLAY-16457: one button cycles Spotify's three states.
	const NEXT_SHUFFLE: Record<TrackifyShuffleMode, TrackifyShuffleMode> = {
		off: 'shuffle',
		shuffle: 'smart',
		smart: 'off'
	};
	const SHUFFLE_TITLE: Record<TrackifyShuffleMode, string> = {
		off: 'Shuffle is off: tracks play in playlist order. Click for shuffle',
		shuffle: 'Shuffle is on: random order. Click for smart shuffle',
		smart: 'Smart shuffle is on: the next track fits the key and tempo. Click to turn shuffle off'
	};
	const shuffleMode = $derived(trackifyQueueView.shuffle_mode);
</script>

<section class="perf-root trackify-player" data-testid="trackify-player">
	<div class="cover" aria-hidden="true">
		{#if deck.stable_id !== null && coverVisible(deck.stable_id)}
			{@const sid = deck.stable_id}
			<img
				src={coverSrc(artworkUrl(sid, 'm'), sid)}
				alt=""
				data-expected-resource-error="artwork-404"
				onload={() => coverLoaded(sid)}
				onerror={() => coverFailed(sid)}
				data-testid="trackify-artwork"
			/>
		{:else}
			<div class="cover-slate" data-testid="trackify-artwork-slate"></div>
		{/if}
	</div>

	<div class="now-playing">
		<p class="eyebrow" data-testid="trackify-status">
			{deck.loading ? 'Loading' : deck.playing ? 'Now playing' : loaded ? 'Paused' : 'Player'}
		</p>
		<h1 title="Now playing track title">{deck.title ?? 'No track loaded'}</h1>
		<p class="artist" title="Now playing artist">
			{deck.artist ??
				(loaded ? 'Unknown artist' : 'Autoplay picks the next track from your last playlist')}
		</p>
		{#if loaded}
			<p class="chips">
				{#if deck.bpm !== null}
					<span class="chip" title="Track tempo in beats per minute, from the library"
						>{deck.bpm.toFixed(1)} BPM</span
					>
				{/if}
				{#if deck.key !== null}
					<span class="chip" title="Track key in Camelot notation, from the library"
						>{deck.key}</span
					>
				{/if}
			</p>
		{/if}
	</div>

	<div class="progress">
		<!-- #16213: until the carried track plays its position is unknown, not 0:00. -->
		<PositionBar
			positionMs={deck.loading ? 0 : positionMs}
			durationMs={deck.loading ? null : deck.duration_ms}
		/>
		<p class="times">
			<span title="Playback position (minutes:seconds)"
				>{deck.loading ? '-:--' : formatMsAsClock(positionMs)}</span
			>
			<span title="Track duration (minutes:seconds)">
				{deck.duration_ms !== null ? formatMsAsClock(deck.duration_ms) : '-:--'}
			</span>
		</p>
	</div>

	<div class="transport">
		<button
			type="button"
			class="play"
			onclick={() => void togglePlay()}
			disabled={!loaded || deck.loading}
			title={playTitle}
			aria-label={deck.loading ? 'Loading' : deck.playing ? 'Pause' : 'Play'}
			data-testid="trackify-play"
		>
			<svg viewBox="0 0 24 24" aria-hidden="true">
				<path
					d={deck.playing && !deck.loading ? TRACKIFY_PAUSE_PATH : TRACKIFY_PLAY_PATH}
					fill="currentColor"
				/>
			</svg>
		</button>
		<button
			type="button"
			class="icon shuffle"
			class:on={shuffleMode !== 'off'}
			onclick={() => setTrackifyShuffleMode(NEXT_SHUFFLE[shuffleMode])}
			title={SHUFFLE_TITLE[shuffleMode]}
			aria-label={SHUFFLE_TITLE[shuffleMode]}
			data-testid="trackify-shuffle"
			data-mode={shuffleMode}
		>
			<svg viewBox="0 0 24 24" aria-hidden="true">
				<path
					d={TRACKIFY_SHUFFLE_PATH}
					fill="none"
					stroke="currentColor"
					stroke-width="1.8"
					stroke-linecap="round"
					stroke-linejoin="round"
				/>
				{#if shuffleMode === 'smart'}
					<path d={TRACKIFY_SPARKLE_PATH} fill="currentColor" />
				{/if}
			</svg>
		</button>
		<button
			type="button"
			class="icon"
			onclick={skipPrevious}
			title="Previous track (restarts this one after 3 seconds)"
			aria-label="Previous track"
			data-testid="trackify-previous"
		>
			<svg viewBox="0 0 24 24" aria-hidden="true"
				><path d={TRACKIFY_PREVIOUS_PATH} fill="currentColor" /></svg
			>
		</button>
		<button
			type="button"
			class="icon skip"
			onclick={skipNext}
			title="Skip to next track"
			aria-label="Skip to next track"
			data-testid="trackify-next"
		>
			<svg viewBox="0 0 24 24" aria-hidden="true"
				><path d={TRACKIFY_NEXT_PATH} fill="currentColor" /></svg
			>
		</button>
	</div>

	<div class="up-next" data-testid="trackify-up-next">
		<p
			class="eyebrow"
			title="What autoplay plays next: your queue first, then the playlist under the shuffle mode"
		>
			Up next
		</p>
		{#if trackifyQueueView.up_next.length === 0}
			<p class="empty">Nothing planned yet: pick a playlist from the left</p>
		{:else}
			<ol>
				{#each trackifyQueueView.up_next as row (row.stable_id)}
					{@const queued = trackifyQueueView.queue.some((q) => q.stable_id === row.stable_id)}
					<li class:queued data-testid="trackify-up-next-row" data-stable-id={row.stable_id}>
						<span class="t">{row.title ?? row.stable_id}</span>
						<span class="a">{row.artist ?? ''}</span>
						{#if queued}
							<button
								type="button"
								class="unqueue"
								onclick={() => removeFromTrackifyQueue(row.stable_id)}
								title="Remove from your queue"
								aria-label="Remove from your queue"
								><svg viewBox="0 0 24 24" aria-hidden="true"
									><path
										d="M6 6l12 12M18 6 6 18"
										fill="none"
										stroke="currentColor"
										stroke-width="2"
									/></svg
								></button
							>
						{/if}
					</li>
				{/each}
			</ol>
		{/if}
	</div>
</section>

<style>
	.trackify-player {
		box-sizing: border-box;
		min-height: 100%;
		display: grid;
		grid-template-columns: minmax(10rem, 18rem) minmax(0, 32rem);
		grid-template-areas:
			'cover info'
			'cover progress'
			'cover transport'
			'cover up-next';
		align-content: center;
		justify-content: center;
		column-gap: 2rem;
		row-gap: 1.25rem;
		padding: 2rem 1.5rem;
		background: var(--rb-bg);
		color: var(--rb-text);
		font-family: var(--rb-font);
	}
	@media (max-width: 640px) {
		.trackify-player {
			grid-template-columns: minmax(0, 1fr);
			grid-template-areas: 'cover' 'info' 'progress' 'transport' 'up-next';
		}
		.cover {
			max-width: 14rem;
			justify-self: center;
		}
	}
	.cover {
		grid-area: cover;
		aspect-ratio: 1;
		width: 100%;
		border-radius: 6px;
		overflow: hidden;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
	}
	.cover img {
		width: 100%;
		height: 100%;
		object-fit: cover;
		display: block;
	}
	.cover-slate {
		width: 100%;
		height: 100%;
		background: var(--rb-panel-raised);
	}
	.now-playing {
		grid-area: info;
		align-self: end;
		min-width: 0;
	}
	.eyebrow {
		margin: 0 0 0.35rem;
		font-size: var(--rb-fs-label);
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--rb-text-dim);
	}
	.now-playing h1 {
		margin: 0;
		font-size: 1.6rem;
		line-height: 1.2;
		overflow-wrap: anywhere;
	}
	.artist {
		margin: 0.35rem 0 0;
		color: var(--rb-text-dim);
	}
	.chips {
		display: flex;
		gap: 0.4rem;
		margin: 0.75rem 0 0;
	}
	.chip {
		padding: 0.15rem 0.5rem;
		border-radius: 3px;
		font-size: var(--rb-fs-label);
		background: var(--rb-panel-raised);
		border: 1px solid var(--rb-border);
		font-variant-numeric: tabular-nums;
	}
	.progress {
		grid-area: progress;
		--text: var(--rb-text);
		--accent: var(--rb-accent);
	}
	.times {
		display: flex;
		justify-content: space-between;
		margin: 0.4rem 0 0;
		font-size: var(--rb-fs-label);
		color: var(--rb-text-dim);
		font-variant-numeric: tabular-nums;
	}
	.transport {
		grid-area: transport;
		display: flex;
		align-items: center;
		gap: 1rem;
	}
	.transport button {
		display: grid;
		place-items: center;
		padding: 0;
		border: none;
		background: none;
		color: var(--rb-text-dim);
		cursor: pointer;
	}
	.transport button svg {
		width: 1.5rem;
		height: 1.5rem;
	}
	.transport button.icon:hover {
		color: var(--rb-text);
	}
	.transport button.shuffle.on {
		color: var(--rb-accent);
	}
	/* Spotify order puts Play in the middle; source order keeps Play first. */
	.transport button.shuffle {
		order: 0;
	}
	.transport button[data-testid='trackify-previous'] {
		order: 1;
	}
	.transport button.play {
		order: 2;
		width: 3rem;
		height: 3rem;
		border-radius: 50%;
		background: var(--rb-accent);
		color: var(--rb-on-accent);
	}
	.transport button.play svg {
		width: 1.4rem;
		height: 1.4rem;
	}
	.transport button.skip {
		order: 3;
	}
	.up-next {
		grid-area: up-next;
		min-width: 0;
	}
	.up-next ol {
		list-style: none;
		margin: 0;
		padding: 0;
		max-height: 12rem;
		overflow-y: auto;
	}
	.up-next li {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 0.8fr) auto;
		gap: 0.6rem;
		align-items: center;
		padding: 0.25rem 0;
		font-size: var(--rb-fs-browser);
		border-bottom: 1px solid var(--rb-border);
	}
	.up-next li.queued .t {
		color: var(--rb-accent-text);
	}
	.up-next .t,
	.up-next .a {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.up-next .a,
	.up-next .empty {
		color: var(--rb-text-dim);
	}
	.up-next .unqueue {
		border: none;
		background: none;
		color: var(--rb-text-dim);
		cursor: pointer;
		font: inherit;
	}
	.transport button:disabled {
		opacity: 0.45;
		cursor: not-allowed;
	}
	.transport button:focus-visible {
		outline: 2px solid var(--rb-accent-glow);
		outline-offset: 2px;
	}
	.unqueue svg {
		width: 0.8em;
		height: 0.8em;
	}
</style>
