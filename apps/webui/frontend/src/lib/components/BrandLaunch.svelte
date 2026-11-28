<script lang="ts">
	import { onMount } from 'svelte';
	import LaunchGlass from '$lib/launch/LaunchGlass.svelte';
	import {
		launch,
		launchLevel,
		launchPhase,
		requestLaunchSkip
	} from '$lib/launch/launch-state.svelte';
	import { launchSkipAllowed, launchWaitingFor } from '$lib/launch/launch-progress';
	import {
		LAUNCH_CLOSE_UNITS,
		LAUNCH_LIFT_FADE_MS,
		LAUNCH_LIFT_FILL_MS,
		LAUNCH_VARIANTS,
		type LaunchBeat
	} from '$lib/launch/launch-timing';

	/**
	 * OPS-10 / OPS-33 (amended Mon 16 Nov 2026): the launch screen, every launch.
	 *
	 * Spin (the halves fling out along the divider as it speeds up), close (the
	 * halves meet as one circle), wordmark ("oDj" on the mark, "open Dj" below),
	 * then OJ's glass fills from real boot milestones until the first library
	 * rows are in. All motion is CSS transform and opacity. State and rules
	 * live in launch-state.svelte.ts; this file only draws them.
	 *
	 * `pinned`: a story holds one beat's end frame (no animation). Never set in the app.
	 */
	let { pinned = null }: { pinned?: LaunchBeat | null } = $props();

	const variant = $derived(LAUNCH_VARIANTS[launch.variant]);
	const visible = $derived(pinned !== null || (launch.enabled && !launch.lifted));
	const skipAllowed = $derived(pinned === null && launchSkipAllowed(launch.milestones));
	const waitingFor = $derived(pinned === null ? launchWaitingFor(launch.milestones) : null);
	const level = $derived(pinned === null ? launchLevel() : 0.35);
	const phase = $derived(pinned ?? launchPhase());

	function skip(): void {
		requestLaunchSkip();
	}

	/** Swallow every key while the screen is up (Space must not start a deck behind it); a non-modifier key skips. */
	function onKey(event: KeyboardEvent): void {
		if (!visible || pinned !== null) return;
		event.preventDefault();
		event.stopImmediatePropagation();
		if (event.type !== 'keydown') return;
		if (
			event.key === 'Shift' ||
			event.key === 'Control' ||
			event.key === 'Alt' ||
			event.key === 'Meta'
		)
			return;
		skip();
	}

	onMount(() => {
		window.addEventListener('keydown', onKey, { capture: true });
		window.addEventListener('keyup', onKey, { capture: true });
		return () => {
			window.removeEventListener('keydown', onKey, { capture: true });
			window.removeEventListener('keyup', onKey, { capture: true });
		};
	});
</script>

{#if visible}
	<div
		class="brand-launch"
		class:brand-launch--pinned={pinned !== null}
		class:brand-launch--reduced={launch.reducedMotion && pinned === null}
		class:brand-launch--lifting={launch.lifting}
		role="dialog"
		aria-modal="true"
		tabindex="-1"
		aria-label="Open DJ launch animation"
		data-testid="launch-screen"
		data-launch-phase={phase}
		data-launch-variant={variant.id}
		style="
			--spin-ms: {variant.spinMs}ms;
			--spin-deg: {variant.spinTurns * 360}deg;
			--fling: {variant.flingUnits}px;
			--close-ms: {variant.closeMs}ms;
			--close: {LAUNCH_CLOSE_UNITS}px;
			--word-ms: {variant.wordmarkMs}ms;
			--lift-fill-ms: {LAUNCH_LIFT_FILL_MS}ms;
			--lift-fade-ms: {LAUNCH_LIFT_FADE_MS}ms;
		"
		data-pinned-beat={pinned}
		onpointerdown={skip}
	>
		<div class="launch-stage">
			<div class="launch-spin" aria-hidden="true">
				<svg class="brand-mark-svg" viewBox="0 0 512 512" xmlns="http://www.w3.org/2000/svg">
					<g class="launch-close-dark">
						<path
							class="brand-half-dark"
							data-testid="brand-launch-half-dark"
							d="M 367.72,144.28 A 188.00,188.00 0 0,0 101.85,410.15 Z"
							fill="#9c4b34"
						/>
					</g>
					<g class="launch-close-light">
						<path
							class="brand-half-light"
							data-testid="brand-launch-half-light"
							d="M 410.15,101.85 A 188.00,188.00 0 0,1 144.28,367.72 Z"
							fill="#D97757"
						/>
					</g>
				</svg>
			</div>
			<span class="launch-word-mark" data-testid="launch-word-mark">oDj</span>
		</div>
		<span class="launch-word-name" data-testid="launch-word-name">open Dj</span>
		<div class="launch-fill" data-testid="launch-fill" data-level={level.toFixed(3)}>
			{#if launch.reducedMotion && pinned === null}
				<div
					class="launch-line"
					role="progressbar"
					aria-label="Loading"
					aria-valuemin="0"
					aria-valuemax="100"
					aria-valuenow={Math.round(level * 100)}
				>
					<div class="launch-line-bar" style="transform: scaleX({level})"></div>
				</div>
			{:else}
				<LaunchGlass {level} size={56} />
			{/if}
		</div>
		<p class="launch-status" data-testid="launch-status" aria-live="polite">{waitingFor ?? ''}</p>
		<p class="launch-hint" data-testid="launch-skip-hint" class:launch-hint--on={skipAllowed}>
			{skipAllowed ? 'press any key to skip' : ''}
		</p>
	</div>
{/if}

<style>
	@font-face {
		font-family: 'Open DJ Wordmark';
		src: url('/fonts/anybody-800-w150-wordmark.woff2') format('woff2');
		font-weight: 800;
		font-display: block;
	}
	.brand-launch {
		position: fixed;
		inset: 0;
		/* Above every app layer (the help and chat buttons, modals up to 12000): nothing behind it may take a click. */
		z-index: 20000;
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 0.75rem;
		background: #050505;
		color: #f4efe9;
		cursor: default;
		user-select: none;
		opacity: 1;
	}
	.brand-launch--lifting {
		opacity: 0;
		transition: opacity var(--lift-fade-ms) ease-out var(--lift-fill-ms);
		pointer-events: none;
	}
	.launch-stage {
		position: relative;
		width: clamp(7rem, 20vw, 12rem);
		aspect-ratio: 1;
	}
	.launch-spin {
		width: 100%;
		height: 100%;
		animation: launch-spin var(--spin-ms) cubic-bezier(0.6, 0, 0.3, 1) both;
		will-change: transform;
	}
	.brand-mark-svg {
		display: block;
		width: 100%;
		height: 100%;
		overflow: visible;
	}
	/* Beat 1: the halves fly apart along the divider as the spin speeds up, and back as it slows. */
	.brand-half-dark {
		animation: launch-fling-dark var(--spin-ms) ease-in-out both;
	}
	.brand-half-light {
		animation: launch-fling-light var(--spin-ms) ease-in-out both;
	}
	/* Beat 2: the halves slide together along the divider into one closed circle. */
	.launch-close-dark {
		animation: launch-close-dark var(--close-ms) ease-out var(--spin-ms) both;
	}
	.launch-close-light {
		animation: launch-close-light var(--close-ms) ease-out var(--spin-ms) both;
	}
	/* Beat 3: "oDj" on the centre of the mark, then "open Dj" below. */
	.launch-word-mark,
	.launch-word-name {
		font-family: 'Open DJ Wordmark', system-ui, sans-serif;
		font-weight: 800;
		font-stretch: 150%;
		letter-spacing: 0.02em;
		opacity: 0;
	}
	.launch-word-mark {
		position: absolute;
		inset: 0;
		display: grid;
		place-items: center;
		color: #ffffff;
		font-size: clamp(1.35rem, 3.9vw, 2.35rem);
		animation: launch-appear calc(var(--word-ms) * 0.45) ease-out
			calc(var(--spin-ms) + var(--close-ms)) both;
	}
	.launch-word-name {
		font-size: clamp(1rem, 2.4vw, 1.5rem);
		color: #f4efe9;
		animation: launch-appear calc(var(--word-ms) * 0.45) ease-out
			calc(var(--spin-ms) + var(--close-ms) + var(--word-ms) * 0.55) both;
	}
	/* Beat 4: the glass shows once the wordmark is in. */
	.launch-fill {
		color: #f4efe9;
		height: 56px;
		display: grid;
		place-items: center;
		opacity: 0;
		animation: launch-appear 200ms ease-out calc(var(--spin-ms) + var(--close-ms) + var(--word-ms))
			both;
	}
	.launch-status,
	.launch-hint {
		margin: 0;
		min-height: 1.2em;
		font-size: 0.8rem;
		color: #a89f97;
	}
	.launch-hint {
		position: absolute;
		bottom: 2rem;
		font-size: 0.72rem;
		letter-spacing: 0.04em;
		opacity: 0;
		transition: opacity 300ms ease-out;
	}
	.launch-hint--on {
		opacity: 0.7;
	}
	.launch-line {
		width: 10rem;
		height: 3px;
		background: #2a2522;
		overflow: hidden;
		border-radius: 2px;
	}
	.launch-line-bar {
		width: 100%;
		height: 100%;
		background: #d97757;
		transform-origin: 0 50%;
	}
	@keyframes launch-spin {
		from {
			transform: rotate(0deg);
		}
		to {
			transform: rotate(var(--spin-deg));
		}
	}
	@keyframes launch-fling-dark {
		0%,
		100% {
			transform: translate(0, 0);
		}
		50% {
			transform: translate(calc(var(--fling) * -1), var(--fling));
		}
	}
	@keyframes launch-fling-light {
		0%,
		100% {
			transform: translate(0, 0);
		}
		50% {
			transform: translate(var(--fling), calc(var(--fling) * -1));
		}
	}
	@keyframes launch-close-dark {
		from {
			transform: translate(0, 0);
		}
		to {
			transform: translate(var(--close), calc(var(--close) * -1));
		}
	}
	@keyframes launch-close-light {
		from {
			transform: translate(0, 0);
		}
		to {
			transform: translate(calc(var(--close) * -1), var(--close));
		}
	}
	@keyframes launch-appear {
		from {
			opacity: 0;
		}
		to {
			opacity: 1;
		}
	}
	/* Reduced motion and pinned frames: closed mark and wordmark at once, no spin, no slide. */
	.brand-launch--reduced .launch-spin,
	.brand-launch--reduced .brand-half-dark,
	.brand-launch--reduced .brand-half-light,
	.brand-launch--reduced .launch-word-mark,
	.brand-launch--reduced .launch-word-name,
	.brand-launch--reduced .launch-fill,
	.brand-launch--pinned .launch-spin,
	.brand-launch--pinned .brand-half-dark,
	.brand-launch--pinned .brand-half-light,
	.brand-launch--pinned .launch-word-mark,
	.brand-launch--pinned .launch-word-name,
	.brand-launch--pinned .launch-fill {
		animation: none;
		opacity: 1;
	}
	.brand-launch--reduced .launch-close-dark,
	.brand-launch--pinned .launch-close-dark {
		animation: none;
		transform: translate(var(--close), calc(var(--close) * -1));
	}
	.brand-launch--reduced .launch-close-light,
	.brand-launch--pinned .launch-close-light {
		animation: none;
		transform: translate(calc(var(--close) * -1), var(--close));
	}
	.brand-launch--reduced.brand-launch--lifting {
		transition: none;
	}
	/* The OS setting, in CSS as well as the class the store sets from it: no spin, no fling, no slide. */
	@media (prefers-reduced-motion: reduce) {
		.launch-spin,
		.brand-half-dark,
		.brand-half-light {
			animation: none;
		}
	}
</style>
