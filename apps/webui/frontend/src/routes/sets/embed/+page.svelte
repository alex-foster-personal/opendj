<script lang="ts">
	/**
	 * SETREC-17116: the embeddable replay. The app's real <Deck> and <Mixer> components,
	 * skins included, driven by a replay bundle with no engine and no daemon
	 * (`$lib/rb/set-replay-embed.svelte`). Built for an <iframe> in a blog column:
	 * the deck area renders at its true app size (`?w=`, default 1280 px) and is scaled
	 * to the frame width, so what a reader sees is the app's own pixels, shrunk.
	 *
	 * The deck area is the app's own: decks 1+3 | mixer | decks 2+4. `?layout=less` (the
	 * default here) is the app's LESS view, two decks and the mixer, which suits a blog
	 * column; `?layout=more` is the four-deck view /performance opens in.
	 *
	 * Query: ?bundle=<replay.json URL> ?skin=<ui skin> ?layout=less|more ?compact=1|0 (MORE's
	 * compact decks, on as in the app at a laptop-height window) ?t=<seconds, still frame>
	 * ?w=<stage px> ?h=<deck area px> ?fit=none
	 */
	import { onMount } from 'svelte';
	import '$lib/rb/theme.css';
	import Deck from '$lib/components/rb/Deck.svelte';
	import Mixer from '$lib/components/rb/Mixer.svelte';
	import { isReplayBuild } from '$lib/odj/odj-mode';
	import { startDeckEffects } from '$lib/rb/deck-effects.svelte';
	import { mixerColumnPx } from '$lib/rb/mixer-width';
	import { setUiSkin, uiPrefs } from '$lib/rb/prefs.svelte';
	import { parseUiSkin } from '$lib/rb/ui-skin';
	import { formatClock } from '$lib/sets/replay-bundle';
	import {
		installReplayEmbed,
		replayEmbed,
		seekEmbed,
		toggleEmbedPlay
	} from '$lib/rb/set-replay-embed.svelte';

	const DEFAULT_STAGE_W = 1280;
	/** The app's deck-area floors (/performance's grid rows): 497 px, 452 px with compact MORE decks. */
	const DEFAULT_DECK_AREA_H = 497;
	const COMPACT_DECK_AREA_H = 452;

	let supported = $state(true);
	let fit = $state(true);
	let stageW = $state(DEFAULT_STAGE_W);
	let frameW = $state(DEFAULT_STAGE_W);
	let stageH = $state(0);
	let deckAreaH = $state(DEFAULT_DECK_AREA_H);
	let compact = $state(true);
	const less = $derived(uiPrefs.deck_layout === 'less');
	const scale = $derived(fit ? Math.min(1, frameW / stageW) : 1);
	const BAR_H = 36;
	const hostH = $derived(Math.ceil(stageH * scale) + BAR_H);

	// Tell a parent page how tall the replay is, so a blog's iframe can size itself (see the hosting note).
	$effect(() => {
		if (window.parent !== window)
			window.parent.postMessage({ type: 'odj-embed-height', height: hostH }, '*');
	});

	function pixelParam(
		params: URLSearchParams,
		name: string,
		fallback: number,
		min: number
	): number {
		const raw = params.get(name);
		if (raw === null) return fallback;
		const px = Number(raw);
		if (!Number.isFinite(px) || px < min)
			throw new Error(`?${name}=${raw} must be a number >= ${min}`);
		return px;
	}

	onMount(() => {
		if (!isReplayBuild()) {
			supported = false;
			return;
		}
		const params = new URLSearchParams(window.location.search);
		const skin = parseUiSkin(params.get('skin') ?? undefined);
		if (skin !== undefined) setUiSkin(skin);
		fit = params.get('fit') !== 'none';
		stageW = pixelParam(params, 'w', DEFAULT_STAGE_W, 640);
		const compactParam = params.get('compact') ?? '1';
		if (compactParam !== '1' && compactParam !== '0')
			throw new Error(`?compact=${compactParam} must be 1 or 0`);
		compact = compactParam === '1';
		const layout = params.get('layout') ?? 'less';
		if (layout !== 'less' && layout !== 'more')
			throw new Error(`?layout=${layout} must be less or more`);
		// In memory only: a viewer's embed never writes the app's saved layout (no setter, no disk sync).
		uiPrefs.deck_layout = layout;
		const defaultH = compact && layout === 'more' ? COMPACT_DECK_AREA_H : DEFAULT_DECK_AREA_H;
		deckAreaH = pixelParam(params, 'h', defaultH, 240);
		// The same per-deck effects /performance starts (lyrics warm-up and the like), fed by the frozen API.
		const stopDeckEffects = startDeckEffects();
		const stopReplay = installReplayEmbed(window.location.search, window.location.href);
		return () => {
			stopReplay();
			stopDeckEffects();
		};
	});
</script>

<svelte:window
	bind:innerWidth={frameW}
	onkeydown={(e) => {
		if (e.code === 'Space') {
			e.preventDefault();
			toggleEmbedPlay();
		}
	}}
/>

<main class="embed-host" data-testid="sets-embed-host" style:height={`${hostH}px`}>
	{#if !supported}
		<p>This route is for the <code>VITE_ODJ_MODE=replay</code> static bundle only.</p>
	{:else if replayEmbed.status === 'error'}
		<p class="err" data-testid="sets-embed-error">
			Could not load this replay: {replayEmbed.error}
		</p>
	{:else}
		<div class="stage-clip" style:height={`${Math.ceil(stageH * scale)}px`}>
			<div
				class="perf-root stage"
				class:deck-layout-less={less}
				class:rb-compact-decks={compact}
				class:pads-hidden={!uiPrefs.show_pads}
				data-testid="sets-embed-stage"
				data-status={replayEmbed.status}
				bind:clientHeight={stageH}
				style:width={`${stageW}px`}
				style:transform={`scale(${scale})`}
			>
				<div
					class="deck-area"
					style:height={`${deckAreaH}px`}
					style:--rb-mixer-w={`${mixerColumnPx(uiPrefs.mixer_stems)}px`}
				>
					<div class="deck-col">
						<Deck deckId={1} />
						<Deck deckId={3} />
					</div>
					<Mixer />
					<div class="deck-col">
						<Deck deckId={2} />
						<Deck deckId={4} />
					</div>
				</div>
			</div>
		</div>
		<footer class="bar">
			<button
				class="play"
				onclick={toggleEmbedPlay}
				disabled={replayEmbed.status !== 'ready'}
				aria-label={replayEmbed.playing ? 'Pause' : 'Play'}
				data-testid="sets-embed-play">{replayEmbed.playing ? 'II' : '>'}</button
			>
			<input
				class="scrub"
				type="range"
				min="0"
				max={replayEmbed.duration_s}
				step="0.05"
				value={replayEmbed.t}
				aria-label="Seek"
				oninput={(e) => seekEmbed(Number(e.currentTarget.value))}
			/>
			<span class="clock">{formatClock(replayEmbed.t)} / {formatClock(replayEmbed.duration_s)}</span
			>
			<a
				class="brand"
				href="https://github.com/alex-foster-personal/opendj"
				target="_blank"
				rel="noopener">Open DJ</a
			>
		</footer>
	{/if}
</main>

<style>
	:global(html),
	:global(body) {
		margin: 0;
		background: #0a0c10;
		overflow: hidden;
	}
	/* As on /performance (#9397): selector-node wrappers stay out of grid/flex layout. */
	:global(.sel-node) {
		display: contents;
	}
	.embed-host {
		width: 100%;
		color: #d6dde6;
		font:
			12px/1.3 system-ui,
			sans-serif;
	}
	.stage-clip {
		overflow: hidden;
		pointer-events: none;
	}
	.stage {
		/* The app's own .perf-root is position: fixed; the embed stage is a plain box. */
		position: relative;
		transform-origin: 0 0;
		/* Own compositing layer, as the app's position: fixed .perf-root has: same text antialiasing. */
		will-change: transform;
	}
	/* The deck-area rules below mirror /performance's (+page.svelte) so the components
	 * get the same box; the image compare (scripts/embed-replay-compare.mjs) holds them to it. */
	.deck-area {
		display: grid;
		grid-template-areas: 'decks-left mixer decks-right';
		grid-template-columns: minmax(0, 1fr) var(--rb-mixer-w) minmax(0, 1fr);
		min-height: 0;
		column-gap: 3px;
		background: #0a0c10;
	}
	.deck-col {
		container-type: inline-size;
		container-name: deck;
		display: flex;
		flex-direction: column;
		gap: 1px;
		min-height: 0;
		background: #0a0c10;
	}
	.deck-col:first-child {
		grid-area: decks-left;
		border-right: 1px solid #3d4652;
	}
	.deck-col:last-child {
		grid-area: decks-right;
		border-left: 1px solid #3d4652;
	}
	.deck-col :global([data-deck='3']),
	.deck-col :global([data-deck='4']) {
		max-height: 600px;
		overflow: hidden;
	}
	.stage.rb-compact-decks:not(.deck-layout-less) :global(.word-lane) {
		display: none;
	}
	.stage.deck-layout-less .deck-col :global([data-deck='3']),
	.stage.deck-layout-less .deck-col :global([data-deck='4']) {
		max-height: 0;
		padding-block: 0;
		opacity: 0;
	}
	.bar {
		display: flex;
		align-items: center;
		gap: 8px;
		height: 36px;
		padding: 0 8px;
		box-sizing: border-box;
	}
	.play {
		width: 28px;
		height: 24px;
		border: 1px solid #3d4652;
		border-radius: 4px;
		background: #161a21;
		color: inherit;
		cursor: pointer;
	}
	.scrub {
		flex: 1;
		min-width: 0;
	}
	.clock {
		font-variant-numeric: tabular-nums;
	}
	.brand {
		color: #8fa3b8;
		text-decoration: none;
	}
	.err {
		padding: 12px;
		color: #ff8a80;
	}
</style>
