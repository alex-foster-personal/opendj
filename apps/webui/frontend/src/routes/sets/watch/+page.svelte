<script lang="ts">
	/**
	 * SETREC-13 hosted replay, watch mode. Static: reads `replay.json` and the
	 * mix it names from the same origin (`?bundle=` overrides the JSON path),
	 * plays the mix through one `<audio>` element and, every animation frame,
	 * folds the recorded control log up to `audio.currentTime` so the app's own
	 * mixer controls (Knob, VFader, Crossfader) move as they were played.
	 * No engine, no Web Audio graph, no /api call: each viewer runs alone.
	 */
	import { onMount } from 'svelte';
	import '$lib/rb/theme.css';
	import { isReplayBuild } from '$lib/odj/odj-mode';
	import {
		formatClock,
		parseReplayDoc,
		replayDecks,
		replayStateAt,
		unitValue,
		type ReplayDoc,
		type ReplayState
	} from '$lib/sets/replay-bundle';
	import Knob from '$lib/components/rb/mixer/Knob.svelte';
	import VFader from '$lib/components/rb/mixer/VFader.svelte';
	import Crossfader from '$lib/components/rb/mixer/Crossfader.svelte';
	import ReplayWaveform from '$lib/components/rb/replay/ReplayWaveform.svelte';
	import type { DeckId } from '$lib/rb/deck-slots';

	const HOT_CUES = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H'] as const;
	const STEMS = ['vocal', 'instrumental', 'drums', 'bass', 'other'] as const;
	const NOOP = (): void => {};

	let status = $state<'unsupported' | 'loading' | 'ready' | 'error'>('loading');
	let error = $state('');
	let doc = $state<ReplayDoc | null>(null);
	let audioUrl = $state('');
	let audio = $state<HTMLAudioElement | null>(null);
	let t = $state(0);
	let playing = $state(false);
	const view = $derived<ReplayState | null>(doc === null ? null : replayStateAt(doc, t));
	const decks = $derived(doc === null ? [] : replayDecks(doc));
	const captured = $derived(new Set(doc?.captured_controls ?? []));

	function bundleUrl(): URL {
		const param = new URL(window.location.href).searchParams.get('bundle');
		return new URL(param ?? '/replay.json', window.location.href);
	}

	onMount(() => {
		if (!isReplayBuild()) {
			status = 'unsupported';
			return;
		}
		const url = bundleUrl();
		fetch(url)
			.then((res) => {
				if (!res.ok) throw new Error(`${url.pathname}: HTTP ${res.status}`);
				return res.json();
			})
			.then(async (raw) => {
				const parsed = parseReplayDoc(raw);
				// Static hosts (Cloudflare Pages) answer Range requests with 200, which leaves
				// <audio> unseekable; the mix is small (<= 24 MiB), so play it from a Blob.
				const mixUrl = new URL(parsed.audio.file, url);
				const mix = await fetch(mixUrl);
				if (!mix.ok) throw new Error(`${mixUrl.pathname}: HTTP ${mix.status}`);
				audioUrl = URL.createObjectURL(await mix.blob());
				doc = parsed;
				document.title = `${doc.title} - Open DJ replay`;
				status = 'ready';
			})
			.catch((err: unknown) => {
				error = err instanceof Error ? err.message : String(err);
				status = 'error';
			});
		let raf = 0;
		const tick = (): void => {
			if (audio !== null) t = audio.currentTime;
			raf = requestAnimationFrame(tick);
		};
		raf = requestAnimationFrame(tick);
		return () => {
			cancelAnimationFrame(raf);
			if (audioUrl !== '') URL.revokeObjectURL(audioUrl);
		};
	});

	function toggle(): void {
		if (audio === null) return;
		if (audio.paused) void audio.play();
		else audio.pause();
	}

	function seek(to: number): void {
		if (audio === null || doc === null) return;
		audio.currentTime = Math.min(Math.max(0, to), doc.audio.duration_s);
	}

	function knob(control: string): number {
		return view === null ? 0.5 : (unitValue(view.values, control) ?? 0.5);
	}

	function lit(control: string): boolean {
		return view !== null && control in view.flashing;
	}

	function deckId(deck: number): DeckId {
		return (deck >= 1 && deck <= 4 ? deck : 1) as DeckId;
	}
</script>

<svelte:window
	onkeydown={(e) => {
		if (e.code === 'Space') {
			e.preventDefault();
			toggle();
		}
	}}
/>

<main class="watch-host perf-root" data-testid="sets-watch-host">
	{#if status === 'unsupported'}
		<p>This route is for the <code>VITE_ODJ_MODE=replay</code> static bundle only.</p>
	{:else if status === 'loading'}
		<p data-testid="sets-watch-loading">Loading the mix...</p>
	{:else if status === 'error'}
		<p class="err" data-testid="sets-watch-error">Could not load this replay: {error}</p>
	{:else if doc !== null && view !== null}
		<header class="bar" data-testid="sets-watch-ready">
			<button
				class="play"
				onclick={toggle}
				aria-label={playing ? 'Pause' : 'Play'}
				data-testid="sets-watch-play"
			>
				{playing ? 'II' : '>'}
			</button>
			<div class="titles">
				<span class="brand">OPEN DJ REPLAY</span>
				<span class="title">{doc.title}</span>
			</div>
			<span class="clock" data-testid="sets-watch-clock"
				>{formatClock(t)} / {formatClock(doc.audio.duration_s)}</span
			>
		</header>

		<audio
			bind:this={audio}
			src={audioUrl}
			preload="auto"
			onplay={() => (playing = true)}
			onpause={() => (playing = false)}
			onended={() => (playing = false)}
		></audio>

		<section class="decks">
			{#each decks as deck (deck)}
				{@const dv = view.decks[deck]}
				<article class="deck" class:live={dv.playing} data-testid="sets-watch-deck-{deck}">
					<div class="deck-head">
						<span class="deck-num">{deck}</span>
						<div class="deck-track">
							<span class="track-title">{dv.play?.title ?? 'No track'}</span>
							<span class="track-artist">{dv.play?.artist ?? ''}</span>
						</div>
						{#if dv.positionMs !== null && dv.play?.duration_ms}
							<span class="deck-time">
								{formatClock(dv.positionMs / 1000)}
								<span class="dim">-{formatClock((dv.play.duration_ms - dv.positionMs) / 1000)}</span
								>
							</span>
						{/if}
					</div>
					<div
						class="deck-progress"
						title={dv.inferred ? 'Playhead inferred from the play log at 1x speed' : ''}
					>
						{#if dv.positionMs !== null && dv.play?.duration_ms}
							<div
								class="fill"
								style:width="{Math.min(100, (dv.positionMs / dv.play.duration_ms) * 100)}%"
							></div>
						{/if}
					</div>
					<div class="cues">
						{#each HOT_CUES as cue (cue)}
							<span class="cue" class:lit={lit(`deck.${deck}.hot_cue.${cue}`)}>{cue}</span>
						{/each}
						<span class="spacer"></span>
						{#each STEMS as stem (stem)}
							{@const id = `deck.${deck}.stem.${stem}.mute`}
							{#if captured.has(id)}
								<span class="stem" class:muted={view.values[id] === true}
									>{stem.slice(0, 3).toUpperCase()}</span
								>
							{/if}
						{/each}
					</div>
				</article>
			{/each}
		</section>

		<ReplayWaveform
			waveform={doc.waveform}
			{t}
			durationS={doc.audio.duration_s}
			mode="zoom"
			height={110}
		/>

		<section class="mixer" data-testid="sets-watch-mixer">
			{#each decks as deck (deck)}
				{@const fader = `deck.${deck}.fader`}
				<div class="strip">
					<span class="strip-label">CH {deck}</span>
					{#each [['trim', 'TRIM'], ['eq.high', 'HI'], ['eq.mid', 'MID'], ['eq.low', 'LOW'], ['filter', 'FILTER']] as [suffix, label] (suffix)}
						{@const id = `deck.${deck}.${suffix}`}
						<div
							class="cell"
							class:uncaptured={!captured.has(id)}
							title={captured.has(id) ? '' : 'not recorded in this mix'}
						>
							<Knob knobId="replay-{id}" {label} value={knob(id)} inert size={30} />
						</div>
					{/each}
					<div class="cell fader-cell" class:uncaptured={!captured.has(fader)}>
						<VFader
							value={view === null ? 1 : (unitValue(view.values, fader) ?? 1)}
							onchange={NOOP}
							label="channel {deck} fader"
							deckId={deckId(deck)}
							playing={view.decks[deck]?.playing ?? false}
						/>
					</div>
				</div>
			{/each}
		</section>
		<div class="xfader" class:uncaptured={!captured.has('mixer.crossfader')}>
			<span class="dim">A</span>
			<Crossfader value={knob('mixer.crossfader')} onchange={NOOP} />
			<span class="dim">B</span>
		</div>

		<ReplayWaveform
			waveform={doc.waveform}
			{t}
			durationS={doc.audio.duration_s}
			mode="overview"
			plays={doc.plays}
			onseek={seek}
			height={40}
		/>

		<footer class="ticker" data-testid="sets-watch-ticker">
			{#if doc.controls.length === 0}
				<span class="dim">
					This recording logged no control moves; the decks follow the play log and the mix is the
					recorded master.
				</span>
			{:else}
				{#each view.recent as ev (ev.t + ev.control)}
					<span class="tick">{formatClock(ev.t)} {ev.control} = {JSON.stringify(ev.value)}</span>
				{/each}
			{/if}
		</footer>
	{/if}
</main>

<style>
	.watch-host {
		min-height: 100vh;
		box-sizing: border-box;
		padding: 16px;
		display: flex;
		flex-direction: column;
		gap: 10px;
		background: var(--rb-bg);
		color: var(--rb-text);
		max-width: 1100px;
		margin: 0 auto;
	}
	.bar {
		display: flex;
		align-items: center;
		gap: 12px;
	}
	.play {
		width: 40px;
		height: 40px;
		border-radius: 50%;
		border: 1px solid var(--rb-border);
		background: var(--rb-accent);
		color: var(--rb-on-accent);
		font-weight: 700;
		cursor: pointer;
	}
	.titles {
		display: flex;
		flex-direction: column;
		min-width: 0;
		flex: 1;
	}
	.brand {
		font-size: 10px;
		letter-spacing: 0.12em;
		color: var(--rb-text-dim);
	}
	.title {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.clock,
	.deck-time {
		font-variant-numeric: tabular-nums;
	}
	.dim {
		color: var(--rb-text-dim);
	}
	.err {
		color: var(--rb-red);
	}
	.decks {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
		gap: 10px;
	}
	.deck {
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 6px;
		padding: 8px;
		display: flex;
		flex-direction: column;
		gap: 6px;
		opacity: 0.7;
	}
	.deck.live {
		opacity: 1;
		border-color: var(--rb-accent);
	}
	.deck-head {
		display: flex;
		align-items: center;
		gap: 8px;
	}
	.deck-num {
		font-weight: 700;
		color: var(--rb-accent-text);
	}
	.deck-track {
		display: flex;
		flex-direction: column;
		flex: 1;
		min-width: 0;
	}
	.track-title,
	.track-artist {
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.track-artist {
		font-size: 12px;
		color: var(--rb-text-dim);
	}
	.deck-progress {
		height: 4px;
		background: var(--rb-panel-raised);
		border-radius: 2px;
		overflow: hidden;
	}
	.fill {
		height: 100%;
		background: var(--rb-accent);
	}
	.cues {
		display: flex;
		gap: 3px;
		flex-wrap: wrap;
	}
	.cue,
	.stem {
		font-size: 10px;
		padding: 2px 5px;
		border-radius: 3px;
		background: var(--rb-panel-raised);
		color: var(--rb-text-dim);
	}
	.cue.lit {
		background: var(--rb-green);
		color: #000;
	}
	.stem {
		background: var(--rb-accent);
		color: var(--rb-on-accent);
	}
	.stem.muted {
		background: var(--rb-panel-raised);
		color: var(--rb-text-dim);
		text-decoration: line-through;
	}
	.spacer {
		flex: 1;
	}
	.mixer {
		display: flex;
		justify-content: center;
		gap: 18px;
		background: var(--rb-panel);
		border: 1px solid var(--rb-border);
		border-radius: 6px;
		padding: 10px;
		flex-wrap: wrap;
	}
	.strip {
		display: flex;
		align-items: center;
		gap: 8px;
	}
	.strip-label {
		font-size: 10px;
		color: var(--rb-text-dim);
		writing-mode: vertical-rl;
	}
	.cell {
		display: flex;
		align-items: center;
	}
	.fader-cell {
		height: 120px;
		width: 34px;
	}
	.uncaptured {
		opacity: 0.35;
	}
	.xfader {
		display: flex;
		align-items: center;
		gap: 8px;
		max-width: 360px;
		width: 100%;
		margin: 0 auto;
	}
	.ticker {
		display: flex;
		flex-direction: column;
		gap: 2px;
		font-size: 11px;
		font-family: ui-monospace, monospace;
		min-height: 60px;
	}
	@media (max-width: 600px) {
		.watch-host {
			padding: 16px;
		}
		.strip-label {
			writing-mode: horizontal-tb;
		}
	}
</style>
