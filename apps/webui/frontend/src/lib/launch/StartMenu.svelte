<script lang="ts">
	import { onMount } from 'svelte';
	import { page } from '$app/stores';
	import ModeThumbnail from '$lib/components/rb/ModeThumbnail.svelte';
	import {
		chooseStartMenuMode,
		highlightStartMenuMode,
		startMenu,
		startMenuKeydown
	} from './start-menu-state.svelte';
	import { startMenuGroups } from './start-menu';
	import {
		fetchMontageVideo,
		mountStartMenuMontage,
		releaseMontageVideo,
		type MontageEnv
	} from './start-menu-montage';
	import { prefersReducedMotion } from '$lib/motion/reduced-motion';

	/**
	 * The start menu (Mon 16 Nov 2026): Practice, Gig, Library, Player over a
	 * still, dark backdrop, keyboard first. The moving montage goes in the
	 * named `start-menu-backdrop-video` slot, which the menu never waits for
	 * (start-menu-montage.ts). State and rules live in start-menu-state.svelte.ts.
	 */
	const groups = startMenuGroups();

	/** The live environment for the montage: one frame, then idle (1 s cap), so it never races the menu's first paint. */
	function browserMontageEnv(): MontageEnv {
		return {
			reducedMotion: () => prefersReducedMotion(),
			afterPaint: (run) => {
				let idle: number | null = null;
				const frame = requestAnimationFrame(() => {
					idle = requestIdleCallback(run, { timeout: 1000 });
				});
				return () => {
					cancelAnimationFrame(frame);
					if (idle !== null) cancelIdleCallback(idle);
				};
			},
			createVideo: () => document.createElement('video'),
			loadVideo: fetchMontageVideo,
			releaseVideo: releaseMontageVideo,
			document,
			log: (message) => console.warn(`[start-menu] ${message}`)
		};
	}

	/** Mounts the montage once the menu has painted; removed with the menu. */
	function montage(slot: HTMLElement): { destroy: () => void } {
		return { destroy: mountStartMenuMontage(slot, browserMontageEnv()) };
	}

	function onKey(event: KeyboardEvent): void {
		if (!startMenu.shown) return;
		// Swallow every key while the menu is up: Space must not reach a deck behind it.
		event.preventDefault();
		event.stopImmediatePropagation();
		if (event.type !== 'keydown') return;
		startMenuKeydown(event.key, $page.url.pathname + $page.url.search);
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

{#if startMenu.shown}
	<div
		class="start-menu"
		role="dialog"
		aria-modal="true"
		aria-label="Start menu"
		data-testid="start-menu"
		tabindex="-1"
	>
		<div class="start-menu-backdrop" aria-hidden="true">
			<div
				class="start-menu-backdrop-video"
				data-slot="start-menu-backdrop-video"
				use:montage
			></div>
			<svg class="start-menu-mark" viewBox="0 0 512 512">
				<path
					d="M 367.72,144.28 A 188.00,188.00 0 0,0 101.85,410.15 Z"
					fill="#9c4b34"
					transform="translate(21.21 -21.21)"
				/>
				<path
					d="M 410.15,101.85 A 188.00,188.00 0 0,1 144.28,367.72 Z"
					fill="#D97757"
					transform="translate(-21.21 21.21)"
				/>
			</svg>
		</div>
		<div class="start-menu-content">
			<p class="start-menu-title">Where to?</p>
			<div class="start-menu-choices" role="group" aria-label="App modes">
				{#each groups as group (group.group)}
					<div
						class="start-menu-group"
						role="group"
						aria-label={group.label}
						data-testid="start-menu-group"
						data-group={group.group}
					>
						<p class="start-menu-group-label" aria-hidden="true">{group.label}</p>
						<div class="start-menu-group-choices">
							{#each group.modes as { mode, key } (mode.id)}
								<button
									type="button"
									id={`start-menu-${mode.id}`}
									class="start-menu-choice"
									class:start-menu-choice--on={startMenu.highlighted === mode.id}
									aria-label={mode.label}
									aria-describedby={`start-menu-${mode.id}-gain`}
									aria-current={startMenu.highlighted === mode.id ? 'true' : undefined}
									data-testid="start-menu-choice"
									data-mode={mode.id}
									onpointerenter={() => highlightStartMenuMode(mode.id)}
									onclick={() =>
										void chooseStartMenuMode(mode.id, $page.url.pathname + $page.url.search)}
								>
									<span class="start-menu-key" aria-hidden="true">{key}</span>
									<ModeThumbnail iconId={mode.iconId} size="wide" />
									<strong class="start-menu-name">{mode.label}</strong>
									<span class="start-menu-gain" id={`start-menu-${mode.id}-gain`}>{mode.gain}</span>
								</button>
							{/each}
						</div>
					</div>
				{/each}
			</div>
			<p class="start-menu-hint">Arrow keys to move, Enter to open, or press 1 to 4</p>
		</div>
	</div>
{/if}

<style>
	.start-menu {
		position: fixed;
		inset: 0;
		z-index: 19990;
		display: grid;
		place-items: center;
		background: #050505;
		color: #f4efe9;
		outline: none;
		/* The menu is dark in every skin, so its mode pictures are too. */
		--mt-skin-gnd: #141920;
		--mt-skin-line: #2b313a;
		--mt-skin-ink: #e9edf1;
		--mt-skin-soft: #7d8590;
		--mt-skin-brand: #d97757;
	}
	.start-menu-backdrop {
		position: absolute;
		inset: 0;
		overflow: hidden;
		display: grid;
		place-items: center;
		pointer-events: none;
	}
	.start-menu-backdrop-video {
		position: absolute;
		inset: 0;
		pointer-events: none;
	}
	.start-menu-mark {
		width: min(70vh, 70vw);
		height: min(70vh, 70vw);
		opacity: 0.12;
	}
	.start-menu-content {
		position: relative;
		display: grid;
		justify-items: center;
		gap: 1.25rem;
		padding: 1rem;
	}
	.start-menu-title {
		margin: 0;
		font-family: 'Open DJ Wordmark', system-ui, sans-serif;
		font-weight: 800;
		font-size: 1.4rem;
		letter-spacing: 0.02em;
	}
	.start-menu-choices {
		display: flex;
		gap: 1.6rem;
		align-items: start;
	}
	.start-menu-group {
		display: grid;
		gap: 0.5rem;
	}
	.start-menu-group-label {
		margin: 0;
		padding-bottom: 0.35rem;
		border-bottom: 1px solid rgba(244, 239, 233, 0.25);
		font-size: 0.72rem;
		letter-spacing: 0.14em;
		text-transform: uppercase;
		opacity: 0.7;
	}
	.start-menu-group-choices {
		display: grid;
		grid-auto-flow: column;
		grid-auto-columns: minmax(0, 13rem);
		gap: 0.9rem;
	}
	.start-menu-choice {
		position: relative;
		display: grid;
		align-content: start;
		gap: 0.45rem;
		padding: 1.5rem 0.9rem 0.9rem;
		border: 1px solid #3a3330;
		border-radius: 8px;
		background: rgba(20, 17, 16, 0.92);
		color: inherit;
		font: inherit;
		text-align: left;
		cursor: pointer;
		transition:
			border-color 120ms ease-out,
			transform 120ms ease-out;
	}
	.start-menu-choice--on {
		border-color: #d97757;
		transform: translateY(-3px);
		background: rgba(217, 119, 87, 0.12);
	}
	.start-menu-key {
		position: absolute;
		top: 0.35rem;
		right: 0.6rem;
		font-size: 0.7rem;
		color: #a89f97;
	}
	.start-menu-name {
		font-size: 1.05rem;
	}
	.start-menu-gain {
		font-size: 0.78rem;
		line-height: 1.3;
		color: #e8ded6;
	}
	.start-menu-hint {
		margin: 0;
		font-size: 0.72rem;
		color: #a89f97;
	}
	@media (prefers-reduced-motion: reduce) {
		.start-menu-choice {
			transition: none;
		}
		.start-menu-choice--on {
			transform: none;
		}
	}
</style>
