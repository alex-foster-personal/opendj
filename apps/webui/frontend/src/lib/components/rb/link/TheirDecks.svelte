<script lang="ts">
	/**
	 * B2BDECKS-01..03: the THEIR DECKS tab of the B2B LINK panel. Read-only: every one of the
	 * other DJ's loaded decks with track, artwork, position, BPM, key, PLAYING / PAUSED, MASTER,
	 * ON AIR, EQ, filter, channel fader, crossfader side and level, plus their crossfader,
	 * master FX and take-over role, and the age of that state. All decisions live in
	 * `$lib/rb/link/their-decks.ts`; this file only paints them.
	 *
	 * Live from the PEER store (`GET /api/v1/b2b/peer/now-playing`, about 3 Hz while any
	 * reader is mounted). Agent twins: `opendj b2b_peer`, the same HTTP route, and
	 * `link_session.peer` in the ui-mirror; `window.musicDjToolsB2b.showTab('decks')` opens it.
	 *
	 * Perf (private-path-redacted): mounted only while the panel is open on this
	 * tab; the view is rebuilt on a 4 Hz clock, never per frame, and holds no audio.
	 */
	import { onMount } from 'svelte';
	import { API_BASE } from '$lib/api/base';
	import { peerDisplayName } from '$lib/rb/link/b2b-shout';
	import { camelotKeyColor } from '$lib/rb/camelot-color';
	import { peerDecks, startPeerPolling } from '$lib/rb/link/b2b-peer.svelte';
	import { theirDecksView } from '$lib/rb/link/their-decks';

	const TICK_MS = 250;
	let nowMs = $state(performance.now());
	onMount(() => {
		const stopPolling = startPeerPolling();
		const tick = setInterval(() => (nowMs = performance.now()), TICK_MS);
		return () => {
			clearInterval(tick);
			stopPolling();
		};
	});

	const who = $derived(peerDisplayName(peerDecks.answer?.machine ?? null));
	const view = $derived(theirDecksView(peerDecks, nowMs, who));
	/** Covers that failed to load, by track, so a missing one shows its placeholder once. */
	let missingArt = $state<Record<string, true>>({});
</script>

<section
	class="their-decks"
	class:live={view.live}
	data-testid="their-decks"
	data-state={view.state}
	aria-label="Their decks"
>
	<div class="head">
		<span class="who" title={`The other DJ: ${view.machine}`}>{view.machine.toUpperCase()}</span>
		<span class="state tone-{view.state}" title={view.headlineTitle} data-testid="their-decks-state"
			>{view.live
				? 'LIVE'
				: view.state === 'not_paired'
					? 'NOT PAIRED'
					: view.state === 'offline'
						? 'OFFLINE'
						: view.state === 'stale'
							? 'STALE'
							: '--'}</span
		>
		<span class="age num" title={view.age.title} data-testid="their-decks-age">{view.age.text}</span
		>
	</div>
	<p class="headline" title={view.headlineTitle} data-testid="their-decks-headline">
		{view.headline}
	</p>

	{#if view.crossfader !== null}
		<div class="mixer-line">
			{#if view.role !== null}<span
					class="role"
					title={view.role.title}
					data-testid="their-decks-role">{view.role.text}</span
				>{/if}
			{#if view.speakers !== null}<span
					class="role"
					class:off={view.speakers.text !== 'SPEAKERS ON'}
					title={view.speakers.title}
					data-testid="their-decks-speakers">{view.speakers.text}</span
				>{/if}
			{#if view.clock !== null}<span
					class="role off"
					title={view.clock.title}
					data-testid="their-decks-clock">{view.clock.text}</span
				>{/if}
			{#if view.build !== null}<span
					class="role off"
					title={view.build.title}
					data-testid="their-decks-build">{view.build.text}</span
				>{/if}
			<span class="cap">XF</span>
			<span
				class="xf"
				class:unknown={!view.crossfader.known}
				title={view.crossfader.title}
				data-testid="their-decks-crossfader"
			>
				{#if view.crossfader.known}<b style:left={`${view.crossfader.frac * 100}%`}
					></b>{:else}--{/if}
			</span>
			{#if view.fx !== null}
				<span
					class="fxs"
					class:unknown={!view.fx.known}
					title={view.fx.title}
					data-testid="their-decks-fx"
				>
					{#if !view.fx.known}FX --{:else if view.fx.chips.length === 0}FX off{:else}{#each view.fx.chips as chip (chip.name)}<span
								class="fxchip"
								class:on={chip.on}>{chip.name}</span
							>{/each}{/if}
				</span>
			{/if}
		</div>
	{/if}

	{#each view.cards as card (card.deck)}
		<article
			class="card"
			data-testid="their-deck"
			data-deck={card.deck}
			data-playing={card.playing}
			data-on-air={card.onAir.onAir}
		>
			<div class="art" title={`Artwork of ${view.machine}'s deck ${card.deck}`}>
				{#if missingArt[card.stableId]}
					<span class="noart">D{card.deck}</span>
				{:else}
					<img
						src={`${API_BASE}${card.artworkPath}`}
						alt=""
						loading="lazy"
						data-testid="their-deck-art"
						onerror={() => (missingArt = { ...missingArt, [card.stableId]: true })}
					/>
				{/if}
			</div>
			<div class="main">
				<div class="tags">
					<span class="deckno" title={`${view.machine}'s deck ${card.deck}`}>D{card.deck}</span>
					<span
						class="play"
						class:on={card.playing}
						title={`${view.machine}'s deck ${card.deck} is ${card.playing ? 'playing' : 'paused'}`}
						>{card.playing ? 'PLAYING' : 'PAUSED'}</span
					>
					{#if card.isMaster}<span
							class="master"
							title={`${view.machine}'s deck ${card.deck} is their tempo MASTER`}>MASTER</span
						>{/if}
					<span
						class="onair"
						class:on={card.onAir.onAir === true}
						class:unknown={card.onAir.onAir === null}
						title={card.onAir.title}
						data-testid="their-deck-onair"
						>{card.onAir.onAir === null
							? 'ON AIR --'
							: card.onAir.onAir
								? card.onAir.label
								: 'OFF AIR'}</span
					>
				</div>
				<div class="track" title={`${card.title} - ${card.artist}`}>
					<span class="title" data-testid="their-deck-title">{card.title}</span>
					<span class="artist">{card.artist}</span>
				</div>
				<div class="prog" title={card.progressTitle}>
					{#if card.progress !== null}<b style:width={`${card.progress * 100}%`}></b>{/if}
				</div>
				<div class="nums">
					<span class="num" title={card.elapsed.title} data-testid="their-deck-elapsed"
						>{card.elapsed.text}</span
					>
					<span class="num" title={card.remaining.title}>{card.remaining.text}</span>
					<span class="num" title={card.bpm.title} data-testid="their-deck-bpm"
						>{card.bpm.text}</span
					>
					<span
						class="num key"
						style:color={camelotKeyColor(card.keyCamelot)}
						title={card.key.title}
						data-testid="their-deck-key">{card.key.text}</span
					>
				</div>
			</div>
			<div class="strip" data-testid="their-deck-mix">
				{#each card.mix.eq as bar (bar.band)}
					<span class="knob" title={bar.title} data-eq={bar.band}>
						<span class="cap"
							>{bar.band === 'high' ? 'HI' : bar.band === 'mid' ? 'MID' : 'LOW'}</span
						>
						<span class="eqbar" class:unknown={!bar.known}>
							{#if bar.known}<b
									class:cut={bar.offset < 0}
									style:height={`${Math.abs(bar.offset) * 50}%`}
								></b>{:else}--{/if}
						</span>
					</span>
				{/each}
				<span class="knob" title={card.mix.filter.title} data-testid="their-deck-filter">
					<span class="cap">FLT</span>
					<span
						class="filter"
						data-side={card.mix.filter.side}
						class:unknown={!card.mix.filter.known}
						>{!card.mix.filter.known
							? '--'
							: card.mix.filter.side === 'off'
								? 'OFF'
								: card.mix.filter.side === 'lp'
									? 'LP'
									: 'HP'}</span
					>
				</span>
				<span class="knob" title={card.mix.fader.title} data-testid="their-deck-fader">
					<span class="cap">CH</span>
					<span class="fader" class:unknown={!card.mix.fader.known}
						>{#if card.mix.fader.known}<b style:height={`${card.mix.fader.frac * 100}%`}
							></b>{:else}--{/if}</span
					>
				</span>
				<span class="knob" title={card.mix.level.title}>
					<span class="cap">LVL</span>
					<span class="level" class:unknown={!card.mix.level.known}
						>{#if card.mix.level.known}<b
								data-band={card.mix.level.band}
								style:height={`${card.mix.level.frac * 100}%`}
							></b>{:else}--{/if}</span
					>
				</span>
				<span class="knob" title={card.assign.title}>
					<span class="cap">XF</span>
					<span class="assign">{card.assign.text}</span>
				</span>
			</div>
		</article>
	{/each}
</section>

<style>
	/* Purple (--rb-link-them) marks the other DJ's channels, as on the PEER row. Flat, 1 px
	   borders, 10 px minimum type, declared tokens only. */
	.their-decks {
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: 8px 10px;
		font-size: max(10px, var(--rb-fs-label));
	}
	.head {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.who {
		color: var(--rb-link-them);
		font-weight: 700;
		letter-spacing: 0.06em;
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.state {
		padding: 1px 4px;
		border-radius: 2px;
		border: 1px solid var(--rb-border);
		color: var(--rb-text-dim);
		font-weight: 700;
	}
	.state.tone-live {
		background: var(--rb-link-them);
		border-color: var(--rb-link-them);
		color: var(--rb-link-them-ink);
	}
	.state.tone-offline,
	.state.tone-stale {
		border-color: var(--rb-orange);
		color: var(--rb-orange);
	}
	.num {
		font-variant-numeric: tabular-nums;
	}
	.age {
		color: var(--rb-text-dim);
	}
	.headline {
		margin: 0;
		color: var(--rb-text-dim);
	}
	.cap {
		color: var(--rb-text-dim);
		font-weight: 700;
		letter-spacing: 0.06em;
	}
	.mixer-line {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.role {
		padding: 1px 4px;
		border-radius: 2px;
		border: 1px solid var(--rb-link-them);
		color: var(--rb-link-them);
		font-weight: 700;
	}
	.role.off {
		border-color: var(--rb-border);
		color: var(--rb-text-dim);
	}
	.xf {
		position: relative;
		flex: 1;
		height: 8px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
	}
	.xf b {
		position: absolute;
		top: -1px;
		bottom: -1px;
		width: 4px;
		margin-left: -2px;
		background: var(--rb-link-them);
	}
	.unknown {
		color: var(--rb-text-dim);
		border-color: transparent;
		text-align: center;
	}
	.fxs {
		display: inline-flex;
		gap: 3px;
		color: var(--rb-text-dim);
	}
	.fxchip {
		padding: 0 3px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
	}
	.fxchip.on {
		border-color: var(--rb-link-them);
		color: var(--rb-link-them);
	}
	.card {
		display: grid;
		grid-template-columns: 48px minmax(0, 1fr);
		grid-template-rows: auto auto;
		gap: 4px 8px;
		padding: 6px;
		border: 1px solid var(--rb-border);
		border-left: 3px solid var(--rb-link-them);
		border-radius: 3px;
		background: var(--rb-link-lane-bg);
	}
	.their-decks:not(.live) .card {
		opacity: 0.55;
	}
	.art {
		width: 48px;
		height: 48px;
		border-radius: 2px;
		overflow: hidden;
		background: var(--rb-border);
		display: flex;
		align-items: center;
		justify-content: center;
	}
	.art img {
		width: 100%;
		height: 100%;
		object-fit: cover;
	}
	.noart {
		color: var(--rb-link-them);
		font-weight: 700;
	}
	.main {
		display: flex;
		flex-direction: column;
		gap: 3px;
		min-width: 0;
	}
	.tags {
		display: flex;
		gap: 4px;
		flex-wrap: wrap;
	}
	.tags > span {
		padding: 0 3px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		color: var(--rb-text-dim);
		font-weight: 700;
	}
	.tags .deckno {
		border-color: var(--rb-link-them);
		color: var(--rb-link-them);
	}
	.tags .play.on {
		color: var(--rb-text);
	}
	.tags .master {
		color: var(--rb-text);
	}
	/* ON AIR is red like the PEER row's tag (LINK-63), body ink for AA. */
	.tags .onair.on {
		border-color: var(--rb-red);
		background: color-mix(in srgb, var(--rb-red) 25%, transparent);
		color: var(--rb-text);
	}
	.track {
		display: flex;
		flex-direction: column;
		min-width: 0;
	}
	.title,
	.artist {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.title {
		color: var(--rb-text);
		font-weight: 700;
	}
	.artist {
		color: var(--rb-text-dim);
	}
	.prog {
		height: 3px;
		background: var(--rb-border);
	}
	.prog b {
		display: block;
		height: 100%;
		background: var(--rb-link-them);
	}
	.nums {
		display: flex;
		gap: 8px;
		color: var(--rb-text);
	}
	.key {
		font-weight: 700;
	}
	.strip {
		grid-column: 1 / -1;
		display: flex;
		gap: 8px;
		align-items: flex-end;
	}
	.knob {
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 2px;
	}
	.eqbar,
	.fader,
	.level {
		position: relative;
		display: block;
		width: 6px;
		height: 22px;
		background: var(--rb-border);
		line-height: 22px;
	}
	.eqbar.unknown,
	.fader.unknown,
	.level.unknown {
		width: auto;
		background: none;
	}
	/* Center line = flat: a boost grows up from it, a cut grows down (PEER row rule). */
	.eqbar b {
		position: absolute;
		left: 0;
		right: 0;
		bottom: 50%;
		background: var(--rb-link-them);
	}
	.eqbar b.cut {
		bottom: auto;
		top: 50%;
		background: var(--rb-orange);
	}
	.fader b,
	.level b {
		position: absolute;
		left: 0;
		right: 0;
		bottom: 0;
		background: var(--rb-link-them);
	}
	.level b[data-band='amber'] {
		background: var(--rb-orange);
	}
	.level b[data-band='red'] {
		background: var(--rb-red);
	}
	.filter,
	.assign {
		height: 22px;
		line-height: 22px;
		font-weight: 700;
		color: var(--rb-text);
	}
	.filter[data-side='off'] {
		color: var(--rb-text-dim);
	}
</style>
