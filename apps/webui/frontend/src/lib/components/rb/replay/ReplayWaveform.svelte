<script lang="ts">
	/**
	 * SETREC-13 hosted replay: the recorded mix's three-band waveform in the
	 * deck waveform colours (--rb-wave-low/mid/high). `zoom` draws a window
	 * scrolling under a fixed centre playhead, like a deck row; `overview`
	 * draws the whole mix with a progress shade and seeks on click.
	 */
	import type { ReplayPlay, ReplayWaveform } from '$lib/sets/replay-bundle';

	interface Props {
		waveform: ReplayWaveform;
		t: number;
		durationS: number;
		mode: 'zoom' | 'overview';
		/** Seconds either side of the playhead in zoom mode. */
		spanS?: number;
		plays?: ReplayPlay[];
		onseek?: (t: number) => void;
		height?: number;
	}

	let {
		waveform,
		t,
		durationS,
		mode,
		spanS = 8,
		plays = [],
		onseek,
		height = 96
	}: Props = $props();

	let canvas = $state<HTMLCanvasElement | null>(null);
	let width = $state(800);

	function token(name: string, fallback: string): string {
		if (typeof document === 'undefined') return fallback;
		const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
		return v === '' ? fallback : v;
	}

	function draw(): void {
		if (canvas === null) return;
		const ctx = canvas.getContext('2d');
		if (ctx === null) return;
		const dpr = window.devicePixelRatio || 1;
		canvas.width = Math.round(width * dpr);
		canvas.height = Math.round(height * dpr);
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		ctx.clearRect(0, 0, width, height);
		const colors = {
			low: token('--rb-wave-low', '#2767d8'),
			mid: token('--rb-wave-mid', '#f0a020'),
			high: token('--rb-wave-high', '#f4f6f8')
		};
		const n = waveform.low.length;
		const start = mode === 'zoom' ? t - spanS : 0;
		const end = mode === 'zoom' ? t + spanS : durationS;
		const mid = height / 2;
		for (let x = 0; x < width; x++) {
			const at = start + ((end - start) * x) / width;
			const i = Math.floor(at / waveform.hop_s);
			if (i < 0 || i >= n) continue;
			for (const band of ['low', 'mid', 'high'] as const) {
				const amp =
					(waveform[band][i] / 255) * mid * (band === 'low' ? 1 : band === 'mid' ? 0.75 : 0.45);
				ctx.fillStyle = colors[band];
				ctx.fillRect(x, mid - amp, 1, amp * 2);
			}
		}
		if (mode === 'overview') {
			for (const play of plays) {
				const x = (Math.max(0, play.start_t) / durationS) * width;
				ctx.fillStyle = token('--rb-text-dim', '#838990');
				ctx.fillRect(x, 0, 1, height);
			}
			ctx.fillStyle = 'rgba(0, 0, 0, 0.45)';
			const px = (t / durationS) * width;
			ctx.fillRect(px, 0, width - px, height);
		}
		ctx.fillStyle = token('--rb-red', '#d0342c');
		const head = mode === 'zoom' ? width / 2 : (t / durationS) * width;
		ctx.fillRect(Math.round(head) - 1, 0, 2, height);
	}

	$effect(() => {
		void [t, width, waveform, mode, spanS, durationS, plays];
		draw();
	});

	function seekFrom(event: MouseEvent): void {
		if (onseek === undefined || mode !== 'overview' || canvas === null) return;
		const rect = canvas.getBoundingClientRect();
		onseek(((event.clientX - rect.left) / rect.width) * durationS);
	}
</script>

<div
	class="replay-wave"
	class:overview={mode === 'overview'}
	bind:clientWidth={width}
	style:height="{height}px"
>
	<canvas
		bind:this={canvas}
		style:width="{width}px"
		style:height="{height}px"
		data-testid="replay-waveform-{mode}"
		onclick={seekFrom}
	></canvas>
</div>

<style>
	.replay-wave {
		width: 100%;
		background: var(--rb-waverow-secondary, #1a1f28);
		border: 1px solid var(--rb-border);
		border-radius: 4px;
		overflow: hidden;
	}
	.overview canvas {
		cursor: pointer;
	}
	canvas {
		display: block;
	}
</style>
