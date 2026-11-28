<script lang="ts">
	// WEBUI-16160: one recorded segment as a waveform with play/pause and
	// click-to-seek (the owner's rule: audio always gets a waveform player).
	// The waveform is decoded from the segment itself on first play, so a
	// page of long recordings costs nothing until one is played.
	import { onDestroy } from 'svelte';
	import { computePeaks, formatClock, seekTimeForClick } from './waveform-peaks';

	let { src, label }: { src: string; label: string } = $props();

	const BUCKETS = 240;
	let audioEl: HTMLAudioElement | undefined = $state();
	let peaks: number[] | null = $state(null);
	let peaksError: string | null = $state(null);
	let decoding = $state(false);
	let playing = $state(false);
	let currentTime = $state(0);
	let duration = $state(0);
	const progress = $derived(duration > 0 ? currentTime / duration : 0);

	async function loadPeaks(): Promise<void> {
		if (peaks !== null || decoding) return;
		decoding = true;
		try {
			const response = await fetch(src);
			if (!response.ok) throw new Error(`HTTP ${response.status}`);
			const context = new OfflineAudioContext(1, 1, 44_100);
			const buffer = await context.decodeAudioData(await response.arrayBuffer());
			peaks = computePeaks(buffer.getChannelData(0), BUCKETS);
		} catch (error) {
			peaksError = `Waveform unavailable: ${error instanceof Error ? error.message : String(error)}`;
		} finally {
			decoding = false;
		}
	}

	function togglePlay(): void {
		if (audioEl === undefined) return;
		void loadPeaks();
		if (audioEl.paused) void audioEl.play();
		else audioEl.pause();
	}

	function seek(event: MouseEvent): void {
		if (audioEl === undefined) return;
		const target = event.currentTarget as HTMLElement;
		const rect = target.getBoundingClientRect();
		audioEl.currentTime = seekTimeForClick(event.clientX - rect.left, rect.width, duration);
		void loadPeaks();
	}

	function seekByKey(event: KeyboardEvent): void {
		if (audioEl === undefined || duration <= 0) return;
		if (event.key === 'ArrowRight')
			audioEl.currentTime = Math.min(duration, audioEl.currentTime + 5);
		else if (event.key === 'ArrowLeft') audioEl.currentTime = Math.max(0, audioEl.currentTime - 5);
		else return;
		event.preventDefault();
	}

	onDestroy(() => audioEl?.pause());
</script>

<div class="seg-player" data-testid="segment-waveform-player">
	<button
		type="button"
		class="seg-play"
		aria-label={playing ? `Pause ${label}` : `Play ${label}`}
		onclick={togglePlay}
	>
		{#if playing}
			<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"
				><rect x="1" y="1" width="3" height="8" fill="currentColor" /><rect
					x="6"
					y="1"
					width="3"
					height="8"
					fill="currentColor"
				/></svg
			>
		{:else}
			<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"
				><path d="M2 1 L9 5 L2 9 Z" fill="currentColor" /></svg
			>
		{/if}
	</button>
	<div
		class="seg-wave"
		role="slider"
		tabindex="0"
		aria-label={`Seek in ${label}`}
		aria-valuemin={0}
		aria-valuemax={Math.round(duration)}
		aria-valuenow={Math.round(currentTime)}
		title={peaksError ?? 'Click to seek'}
		onclick={seek}
		onkeydown={seekByKey}
	>
		{#if peaks}
			<svg
				class="seg-bars"
				viewBox={`0 0 ${BUCKETS} 100`}
				preserveAspectRatio="none"
				aria-hidden="true"
			>
				{#each peaks as peak, i (i)}
					<rect
						x={i + 0.15}
						width="0.7"
						y={50 - Math.max(1, peak * 48)}
						height={Math.max(2, peak * 96)}
						class:played={i / BUCKETS < progress}
					/>
				{/each}
			</svg>
		{:else}
			<span class="seg-line" aria-hidden="true"></span>
		{/if}
		<span class="seg-head" style:left={`${progress * 100}%`} aria-hidden="true"></span>
	</div>
	<span class="seg-clock">{formatClock(currentTime)} / {formatClock(duration)}</span>
	<audio
		bind:this={audioEl}
		{src}
		preload="metadata"
		onplay={() => (playing = true)}
		onpause={() => (playing = false)}
		onended={() => (playing = false)}
		ontimeupdate={() => (currentTime = audioEl?.currentTime ?? 0)}
		onloadedmetadata={() => (duration = audioEl?.duration ?? 0)}
	></audio>
</div>

<style>
	.seg-player {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr) auto;
		align-items: center;
		gap: 8px;
		min-width: 0;
	}
	.seg-play {
		width: 24px;
		height: 24px;
		padding: 0;
		display: grid;
		place-items: center;
	}
	.seg-wave {
		position: relative;
		height: 32px;
		background: var(--rb-bg);
		border: 1px solid var(--rb-border);
		cursor: pointer;
		overflow: hidden;
	}
	.seg-wave:focus-visible {
		outline: 1px solid var(--rb-focus-ring);
	}
	.seg-bars {
		width: 100%;
		height: 100%;
		display: block;
	}
	.seg-bars rect {
		fill: var(--rb-text-dim);
	}
	.seg-bars rect.played {
		fill: var(--rb-wave-mono);
	}
	.seg-line {
		position: absolute;
		left: 0;
		right: 0;
		top: 50%;
		border-top: 1px solid var(--rb-border);
	}
	.seg-head {
		position: absolute;
		top: 0;
		bottom: 0;
		width: 1px;
		background: var(--rb-text);
		pointer-events: none;
	}
	.seg-clock {
		font-variant-numeric: tabular-nums;
		color: var(--rb-text-dim);
		font-size: var(--rb-fs-label);
		white-space: nowrap;
	}
</style>
