<script lang="ts">
	/**
	 * LINK-24 PEER row: read-only view of what the OTHER laptop in the B2B set is
	 * playing, under the Link sync lane. Title/artist, key (Camelot hue), playing
	 * BPM, time left, and the track's overview waveform with a playhead that
	 * advances from the last answer at the deck's tempo between polls.
	 *
	 * Not a deck: no load, play, seek or cues. Inert with the named reason when
	 * there is no peer; greyed (never shown as live) once the last answer is
	 * older than the engine's liveness limit (LINKROLE-02). Lazy-loaded by WaveformStack, so it and its store cost the
	 * main bundle nothing.
	 *
	 * Perf (private-path-redacted): repaints at 10 Hz, not per frame,
	 * and only while a peer deck is shown; each paint walks the overview's points once.
	 *
	 * LINK-27/28 mix strip (EQ bars, filter dot, channel fader, level meter, FX chips):
	 * derived from the peer answer only, so it is rebuilt once per poll (about 3 Hz),
	 * never on the 10 Hz playhead tick. A field the peer does not send shows a dash
	 * titled "not reported by peer".
	 *
	 * LINK-60..42 (design audit items 9, 10, 13, 14): a failure is ONE plain line on
	 * the text line (never over the waveform), with the raw reason, error and peer
	 * URL only in its title. When a linked session drops, the whole row becomes the
	 * drop banner (link-drop.svelte.ts): held with Play solo, solo with Rejoin, and
	 * the short "connection back" note after an auto-restore.
	 */
	import { PEER_FALLBACK_NAME, peerDisplayName } from '$lib/rb/link/b2b-shout';
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import {
		linkDrop,
		linkDropBannerNow,
		linkDropPlaySolo,
		linkDropRejoin
	} from '$lib/rb/link/link-drop.svelte';
	import { clockLabel } from '$lib/rb/link/link-drop-policy';
	import { onDestroy } from 'svelte';
	import { camelotKeyColor } from '$lib/rb/camelot-color';
	import {
		peerFreshness,
		peerMixView,
		peerPlayheadFraction,
		peerReadouts,
		peerDeckOnAir,
		peerReasonLine,
		primaryPeerDeck,
		projectPeerPosition,
		readdressNote
	} from '$lib/rb/link/b2b-peer';
	import { peerDecks, peerOverviews, startPeerPolling } from '$lib/rb/link/b2b-peer.svelte';
	import { uiPrefs } from '$lib/rb/prefs.svelte';

	const stopPolling = startPeerPolling();
	onDestroy(stopPolling);

	const PAINT_MS = 100;
	let nowMs = $state(performance.now());
	const tick = setInterval(() => (nowMs = performance.now()), PAINT_MS);
	onDestroy(() => clearInterval(tick));

	const deck = $derived(primaryPeerDeck(peerDecks.answer));
	// LINK-34: never a raw hostname in copy.
	const machine = $derived(peerDisplayName(peerDecks.answer?.machine ?? null));
	const fresh = $derived(peerFreshness(peerDecks, nowMs));
	const live = $derived(deck !== null && peerDecks.reason === null && fresh.live);
	// Link carries tempo and beat on its own path; say so when only the peer channel is down.
	const linkUp = $derived(linkSession.enabled && linkSession.connected && linkSession.peers > 0);
	const downSince = $derived(
		linkDrop.state.peerChannelDownSinceMs === null
			? null
			: clockLabel(linkDrop.state.peerChannelDownSinceMs)
	);
	const raw = $derived({
		message: peerDecks.message,
		peerUrl: peerDecks.peerUrl,
		readdress: peerDecks.readdress ?? null
	});
	// B2BREADDR-05: the partner was found at a new address; said in the name's hover, with both addresses.
	const movedNote = $derived(readdressNote(peerDecks.readdress, machine));
	const reasonLine = $derived(
		peerDecks.reason !== null
			? peerReasonLine(peerDecks.reason, machine, downSince, linkUp, raw)
			: deck === null && peerDecks.answer !== null
				? {
						text: `${machine[0].toUpperCase()}${machine.slice(1)} has no track loaded.`,
						title: 'The other laptop answers, but none of its decks has a track.'
					}
				: !fresh.live && peerDecks.answer !== null
					? peerReasonLine('stale', machine, downSince, linkUp, raw)
					: null
	);
	// The drop banner (held / solo / back / restored), or null. Reads the peer
	// store and Link fields so it re-derives when either moves.
	const banner = $derived.by(() => {
		void linkDrop.state;
		void peerDecks.reason;
		void peerDecks.answer;
		void linkSession.lastError;
		return linkDropBannerNow();
	});
	let dropBusy = $state(false);
	async function dropAction(action: () => Promise<unknown>): Promise<void> {
		dropBusy = true;
		try {
			await action();
		} catch (error) {
			// Already toasted by the dispatcher and shown on the banner (actionError).
			console.error('[link-drop]', error);
		} finally {
			dropBusy = false;
		}
	}
	const positionS = $derived(
		deck === null || peerDecks.receivedAtMs === null
			? null
			: projectPeerPosition(deck, peerDecks.receivedAtMs, live ? nowMs : peerDecks.receivedAtMs)
	);
	const readouts = $derived(deck === null ? null : peerReadouts(deck, positionS, machine));
	const mix = $derived(
		deck === null || peerDecks.answer === null ? null : peerMixView(deck, peerDecks.answer, machine)
	);
	const keyColor = $derived(deck === null ? null : camelotKeyColor(deck.key_camelot));
	const overview = $derived(deck === null ? undefined : peerOverviews.byId.get(deck.stable_id));
	const ageTitle = $derived(
		fresh.ageMs === null
			? 'No answer from the peer yet'
			: `Last peer answer ${(fresh.ageMs / 1000).toFixed(1)} s ago${peerDecks.rttMs === null ? '' : `, round trip ${peerDecks.rttMs.toFixed(0)} ms`}. Older than ${((peerDecks.liveness?.max_age_ms ?? 0) / 1000).toFixed(1)} s (this engine's limit) greys the row out.`
	);
	const otherDecks = $derived(
		(peerDecks.answer?.decks ?? []).filter((d) => deck !== null && d.deck !== deck.deck)
	);
	// LINKAIR-01: ON AIR per deck is THEIR engine's verdict (LINK joined, Speakers on, mixer open).
	// LINK-107: the tag says whose output it is; the demo partner's is not heard at all.
	const demo = $derived(peerDecks.answer?.demo === true);
	const onAir = $derived(deck === null ? null : peerDeckOnAir(deck, machine, demo));
	const othersOnAir = $derived(
		otherDecks.map((d) => ({ deck: d, air: peerDeckOnAir(d, machine, demo) }))
	);

	let canvasEl: HTMLCanvasElement | null = $state(null);
	let cssW = $state(0);
	let cssH = $state(0);
	let colors = $state.raw<{
		low: string;
		mid: string;
		high: string;
		playhead: string;
		idle: string;
	} | null>(null);

	$effect(() => {
		const el = canvasEl;
		if (!el) return;
		void uiPrefs.theme;
		void uiPrefs.ui_skin;
		void uiPrefs.wave_palette;
		const css = getComputedStyle(el);
		const read = (name: string): string => {
			const value = css.getPropertyValue(name).trim();
			if (value === '')
				throw new Error(`PEER row: ${name} is not defined (needs .perf-root, theme.css)`);
			return value;
		};
		colors = {
			low: read('--rb-wave-low'),
			mid: read('--rb-wave-mid'),
			high: read('--rb-wave-high'),
			playhead: read('--rb-link-red'),
			idle: read('--rb-border')
		};
		const observer = new ResizeObserver((entries) => {
			cssW = Math.round(entries[0].contentRect.width);
			cssH = Math.round(entries[0].contentRect.height);
		});
		observer.observe(el);
		return () => observer.disconnect();
	});

	$effect(() => {
		const el = canvasEl;
		const c = colors;
		if (!el || !c || cssW === 0 || cssH === 0) return;
		const ctx = el.getContext('2d');
		if (!ctx) throw new Error('PEER row: no 2d canvas context');
		const dpr = window.devicePixelRatio || 1;
		if (el.width !== cssW * dpr || el.height !== cssH * dpr) {
			el.width = cssW * dpr;
			el.height = cssH * dpr;
		}
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		ctx.clearRect(0, 0, cssW, cssH);
		const ov = overview;
		const frac = deck === null ? null : peerPlayheadFraction(positionS, deck.duration_s);
		if (ov !== undefined && ov.length > 0) {
			const mid = cssH / 2;
			const playedX = frac === null ? 0 : frac * cssW;
			for (let x = 0; x < cssW; x++) {
				const i = Math.min(ov.length - 1, Math.floor((x / cssW) * ov.length));
				const lo = ov.low[i] ?? 0;
				const mi = ov.mid[i] ?? 0;
				const hi = ov.high[i] ?? 0;
				ctx.globalAlpha = (live ? 1 : 0.35) * (x < playedX ? 0.45 : 1);
				const bands: Array<[number, string]> =
					ov.kind === 'tri'
						? [
								[lo, c.low],
								[mi, c.mid],
								[hi, c.high]
							]
						: [[Math.max(lo, mi, hi), c.low]];
				for (const [v, color] of bands) {
					const h = Math.max(1, v * (cssH - 2));
					ctx.fillStyle = color;
					ctx.fillRect(x, mid - h / 2, 1, h);
				}
			}
			ctx.globalAlpha = 1;
		} else {
			ctx.fillStyle = c.idle;
			ctx.fillRect(0, Math.round(cssH / 2), cssW, 1);
		}
		if (frac !== null) {
			ctx.fillStyle = live ? c.playhead : c.idle;
			ctx.fillRect(Math.round(frac * cssW), 0, 2, cssH);
		}
	});
</script>

<div
	class="rb-peerrow"
	class:dropped={banner !== null}
	data-peer-row
	data-peer-live={live}
	data-peer-reason={peerDecks.reason ?? ''}
>
	{#if banner !== null}
		<div
			class="drop-banner"
			data-link-drop
			data-tone={banner.tone}
			role="alert"
			title={banner.title}
		>
			<span class="drop-text">
				<span class="drop-msg">{banner.message}</span>
				<span class="drop-detail">{banner.detail}</span>
			</span>
			{#if banner.action === 'solo'}
				<button
					class="rb-lit-button drop-solo"
					data-testid="link-drop-solo"
					disabled={dropBusy}
					title="Leave Link and keep the tempo where it is, so it is this laptop's own again"
					onclick={() => void dropAction(linkDropPlaySolo)}>Play solo</button
				>
			{:else if banner.action === 'rejoin'}
				<button
					class="rb-lit-button lit drop-rejoin"
					data-testid="link-drop-rejoin"
					disabled={dropBusy}
					title="Join Link again and follow the session: the decks glide onto the shared beat by small tempo nudges"
					onclick={() => void dropAction(linkDropRejoin)}>Rejoin</button
				>
			{/if}
		</div>
	{:else}
		<div class="peer-gutter">
			<span class="peer-label" class:idle={!live} title={ageTitle}>PEER</span>
			<span
				class="peer-machine"
				data-peer-state={peerDecks.readdress?.state ?? ''}
				title={`${machine === PEER_FALLBACK_NAME ? 'The other laptop' : `The other laptop: ${machine}`}${peerDecks.peerUrl ? ` at ${peerDecks.peerUrl}` : ''}${movedNote ? `\n${movedNote}` : ''}`}
				>{machine}</span
			>
			<span class="peer-age" title={ageTitle}
				>{fresh.ageMs === null ? '--' : `${(fresh.ageMs / 1000).toFixed(1)}s`}</span
			>
		</div>
		<div class="peer-body" class:idle={!live}>
			<canvas class="peer-canvas" bind:this={canvasEl} aria-hidden="true"></canvas>
			{#if reasonLine !== null}
				<div class="peer-text peer-reasonline">
					<span class="peer-reason" title={reasonLine.title}>{reasonLine.text}</span>
				</div>
			{:else if deck !== null && readouts !== null}
				<div class="peer-text">
					<span
						class="peer-deck"
						title={`${machine}'s deck ${deck.deck}${deck.is_master ? ' (its master)' : ''}, ${deck.playing ? 'playing' : 'paused'}`}
						>D{deck.deck}{deck.playing ? '' : ' paused'}</span
					>
					{#if onAir !== null && onAir.onAir === true}
						<span class="peer-onair" title={onAir.title} data-peer-onair={deck.deck}
							>{onAir.label}</span
						>
					{:else if onAir !== null && onAir.onAir === null}
						<span class="peer-onair-unknown" title={onAir.title} data-peer-onair-unknown={deck.deck}
							>--</span
						>
					{/if}
					<span
						class="peer-title"
						title={`${deck.title ?? 'Untitled'} - ${deck.artist ?? 'unknown artist'}`}
						>{deck.title ?? 'Untitled'}{#if deck.artist}<span class="peer-artist">
								- {deck.artist}</span
							>{/if}</span
					>
					<span class="peer-num peer-key" style:color={keyColor} title={readouts.key.title}
						>{readouts.key.text}</span
					>
					<span class="peer-num" title={readouts.bpm.title}>{readouts.bpm.text}</span>
					<span class="peer-num" title={readouts.remaining.title}>{readouts.remaining.text}</span>
					{#if mix !== null}
						<span class="peer-mix" data-peer-mix>
							<span class="peer-eq">
								{#each mix.eq as bar (bar.band)}
									<span
										class="peer-eqbar"
										class:unknown={!bar.known}
										title={bar.title}
										data-peer-eq={bar.band}
									>
										{#if bar.known}
											<span
												class="peer-eqfill"
												class:cut={bar.offset < 0}
												style:height={`${Math.abs(bar.offset) * 50}%`}
											></span>
										{:else}--{/if}
									</span>
								{/each}
							</span>
							<span
								class="peer-filter"
								data-side={mix.filter.side}
								class:unknown={!mix.filter.known}
								title={mix.filter.title}
								data-peer-filter
							>
								{#if !mix.filter.known}--{:else if mix.filter.side === 'off'}<span
										class="peer-filterdot"
									></span>{:else}<span
										class="peer-filterside"
										style:opacity={0.5 + 0.5 * mix.filter.depth}
										>{mix.filter.side === 'lp' ? 'LP' : 'HP'}</span
									>{/if}
							</span>
							<span
								class="peer-fader"
								class:unknown={!mix.fader.known}
								title={mix.fader.title}
								data-peer-fader
							>
								{#if mix.fader.known}<span
										class="peer-faderfill"
										style:height={`${mix.fader.frac * 100}%`}
									></span>{:else}--{/if}
							</span>
							<span
								class="peer-level"
								class:unknown={!mix.level.known}
								title={mix.level.title}
								data-peer-level
							>
								{#if mix.level.known}<span
										class="peer-levelfill"
										data-band={mix.level.band}
										style:width={`${mix.level.frac * 100}%`}
									></span>{:else}--{/if}
							</span>
							<span
								class="peer-fxs"
								class:unknown={!mix.fx.known}
								title={mix.fx.title}
								data-peer-fx
							>
								{#if !mix.fx.known}--{:else if mix.fx.chips.length === 0}FX off{:else}{#each mix.fx.chips as chip (chip.name)}<span
											class="peer-fxchip"
											class:on={chip.on}>{chip.name}</span
										>{/each}{/if}
							</span>
						</span>
					{/if}
					{#if otherDecks.length > 0}
						{#each othersOnAir as other (other.deck.deck)}
							{#if other.air.onAir === true}
								<span
									class="peer-onair"
									title={`${other.deck.title ?? 'Untitled'}. ${other.air.title}`}
									data-peer-onair={other.deck.deck}>D{other.deck.deck} {other.air.label}</span
								>
							{/if}
						{/each}
						<span
							class="peer-more"
							title={othersOnAir
								.map(
									(o) =>
										`D${o.deck.deck}: ${o.deck.title ?? 'Untitled'} (${o.deck.playing ? 'playing' : 'paused'}). ${o.air.title}`
								)
								.join('\n')}>+{otherDecks.length}</span
						>
					{/if}
				</div>
			{/if}
		</div>
	{/if}
</div>

<style>
	.rb-peerrow {
		display: flex;
		/* Fills the lanes track: 30 px under the sync lane, the whole track after Play solo hides it. */
		flex: 1 0 var(--rb-peerrow-h);
		min-height: var(--rb-peerrow-h);
		background: var(--rb-link-lane-bg);
		border-bottom: 1px solid var(--rb-border);
		box-sizing: border-box;
		font-family: var(--rb-font);
		font-size: max(10px, var(--rb-fs-label));
	}
	/* Same width as WaveGutter / the sync lane gutter. */
	.peer-gutter {
		width: 160px;
		flex: none;
		display: flex;
		align-items: center;
		gap: 6px;
		padding: 0 6px 0 4px;
		border-right: 1px solid var(--rb-border);
		border-left: 2px solid var(--rb-link-them);
		box-sizing: border-box;
		overflow: hidden;
	}
	/* Purple is Link's colour (the maintainer, Sat 10 Oct 2026: "decks from other machines should
	   also go purple ... but with existing designs"): the other DJ's row keeps its design
	   and takes a Link-purple label and gutter edge (5.5:1 dark, 5.7:1 light, 6.0:1 gothic). */
	.peer-label {
		font-size: max(10px, var(--rb-fs-label));
		font-weight: 700;
		letter-spacing: 0.1em;
		color: var(--rb-link-them);
	}
	.peer-label.idle {
		color: var(--rb-text-dim);
	}
	.peer-machine {
		color: var(--rb-text-dim);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		flex: 1;
		min-width: 0;
	}
	.peer-age {
		color: var(--rb-text-dim);
		font-variant-numeric: tabular-nums;
	}
	.peer-body {
		position: relative;
		flex: 1;
		min-width: 0;
	}
	/* Text on the top line, the overview under it: never painted over each other. */
	.peer-canvas {
		position: absolute;
		top: 13px;
		left: 0;
		right: 0;
		bottom: 0;
		width: 100%;
		height: 100%;
		display: block;
	}
	.peer-text {
		position: absolute;
		top: 0;
		left: 6px;
		right: 6px;
		height: 13px;
		line-height: 13px;
		display: flex;
		align-items: center;
		gap: 8px;
		pointer-events: auto;
		white-space: nowrap;
		color: var(--rb-text);
	}
	.peer-body.idle .peer-text:not(.peer-reasonline) {
		opacity: 0.5;
	}
	.peer-deck {
		color: var(--rb-text-dim);
		font-weight: 700;
	}
	.peer-title {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		font-weight: 600;
	}
	.peer-artist {
		font-weight: 400;
		color: var(--rb-text-dim);
	}
	.peer-num {
		font-variant-numeric: tabular-nums;
		font-weight: 700;
	}
	.peer-key {
		color: var(--rb-text-dim);
	}
	/* LINK-63: red marks ON AIR (border and wash); the label stays body ink for AA. */
	.peer-onair {
		flex: none;
		padding: 0 4px;
		border: 1px solid var(--rb-red);
		border-radius: 2px;
		background: color-mix(in srgb, var(--rb-red) 25%, transparent);
		color: var(--rb-text);
		font-weight: 700;
		letter-spacing: 0.06em;
		line-height: 11px;
	}
	.peer-onair-unknown {
		flex: none;
		color: var(--rb-text-dim);
	}
	.peer-more {
		color: var(--rb-text-dim);
	}
	/* LINK-27/28 mix strip: everything fits the 13px text line. */
	.peer-mix {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		flex: none;
	}
	.peer-mix .unknown {
		color: var(--rb-text-dim);
		background: none;
		border-color: transparent;
		text-align: center;
	}
	.peer-eq {
		display: inline-flex;
		gap: 1px;
	}
	.peer-eqbar,
	.peer-fader {
		position: relative;
		display: inline-block;
		width: 4px;
		height: 11px;
		background: var(--rb-border);
		line-height: 11px;
		font-size: max(10px, var(--rb-fs-label));
	}
	.peer-eqbar.unknown,
	.peer-fader.unknown {
		width: auto;
	}
	/* Center line = flat; a boost grows up from it, a cut grows down. */
	.peer-eqfill {
		position: absolute;
		left: 0;
		right: 0;
		bottom: 50%;
		background: var(--rb-accent);
	}
	.peer-eqfill.cut {
		bottom: auto;
		top: 50%;
		background: var(--rb-orange);
	}
	.peer-faderfill {
		position: absolute;
		left: 0;
		right: 0;
		bottom: 0;
		background: var(--rb-text-dim);
	}
	.peer-filter {
		display: inline-flex;
		align-items: center;
		justify-content: center;
		min-width: 8px;
		height: 11px;
	}
	/* Bypass is a hollow dot; an engaged filter names its side, so a mono skin still reads it. */
	.peer-filterside {
		font-size: max(10px, var(--rb-fs-label));
		font-weight: 700;
		line-height: 11px;
		padding: 0 2px;
		border-radius: 2px;
		color: var(--rb-bg);
	}
	.peer-filter[data-side='lp'] .peer-filterside {
		background: var(--rb-accent);
	}
	.peer-filter[data-side='hp'] .peer-filterside {
		background: var(--rb-orange);
	}
	.peer-filterdot {
		width: 4px;
		height: 4px;
		border-radius: 50%;
		border: 1px solid var(--rb-text-dim);
	}
	.peer-level {
		position: relative;
		display: inline-block;
		width: 32px;
		height: 5px;
		background: var(--rb-border);
		line-height: 5px;
		font-size: max(10px, var(--rb-fs-label));
	}
	.peer-level.unknown {
		height: 11px;
		line-height: 11px;
		width: auto;
	}
	.peer-levelfill {
		position: absolute;
		left: 0;
		top: 0;
		bottom: 0;
		background: var(--rb-link-ok);
	}
	.peer-levelfill[data-band='amber'] {
		background: var(--rb-link-warn);
	}
	.peer-levelfill[data-band='red'] {
		background: var(--rb-link-red);
	}
	.peer-fxs {
		display: inline-flex;
		gap: 2px;
		font-size: max(10px, var(--rb-fs-label));
		color: var(--rb-text-dim);
		text-transform: uppercase;
	}
	.peer-fxchip {
		padding: 0 3px;
		border: 1px solid var(--rb-border);
		border-radius: 2px;
		line-height: 11px;
	}
	.peer-fxchip.on {
		color: var(--rb-text);
		border-color: var(--rb-link-ok);
		background: color-mix(in srgb, var(--rb-link-ok) 30%, transparent);
	}
	/* One plain line in the text slot, never over the overview. */
	.peer-reason {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		color: var(--rb-orange);
	}
	/* LINK-60..42 drop banner: the whole row, mock v5 card V5-3. Tone = bottom rule. */
	.rb-peerrow.dropped {
		background: var(--rb-panel);
	}
	.drop-banner {
		flex: 1;
		min-width: 0;
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 2px 10px;
		border-bottom: 2px solid var(--rb-red);
		box-sizing: border-box;
	}
	.drop-banner[data-tone='solo'] {
		border-bottom-color: var(--rb-orange);
	}
	.drop-banner[data-tone='back'],
	.drop-banner[data-tone='restored'] {
		border-bottom-color: var(--rb-green);
	}
	.drop-text {
		flex: 1;
		min-width: 0;
		display: flex;
		flex-direction: column;
	}
	.drop-msg,
	.drop-detail {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.drop-msg {
		font-size: var(--rb-fs-browser);
		line-height: 13px;
		font-weight: 600;
		color: var(--rb-text);
	}
	.drop-detail {
		font-size: max(10px, var(--rb-fs-label));
		line-height: 12px;
		color: var(--rb-text-dim);
	}
	.drop-banner button {
		flex: none;
		font-size: max(10px, var(--rb-fs-label));
		font-weight: 700;
		padding: 3px 10px;
	}
	.drop-banner .drop-solo {
		border-color: var(--rb-orange);
		color: var(--rb-orange);
	}
</style>
