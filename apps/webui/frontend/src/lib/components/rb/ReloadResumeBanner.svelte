<script lang="ts">
	// RESCUE-07: decks that were playing before a reload come back stopped.
	// Say so and offer one click (which also satisfies the browser's audio
	// gesture rule) instead of leaving the operator to notice the silence.
	import { dispatchPerformanceCommand } from '$lib/rb/performance-ipc.svelte';
	import {
		acceptReloadResume,
		answerRecordingContinue,
		dismissReloadResume,
		reloadResume
	} from '$lib/rb/reload-resume.svelte';

	import { deckStates } from '$lib/player/state.svelte';
	import { selectorNode } from '$lib/keyboard/selector-register';
	import { bannerLeafSelId, bannerSelId } from './banner-selector-ids';

	let busy = $state(false);

	// Started by hand (or by an agent's `play`): the offer has been answered.
	$effect(() => {
		const offer = reloadResume.offer;
		if (offer !== null && !busy && offer.decks.every((deck) => deckStates[deck].playing)) {
			dismissReloadResume();
		}
	});

	async function _resume(): Promise<void> {
		busy = true;
		try {
			await acceptReloadResume(dispatchPerformanceCommand);
		} finally {
			busy = false;
		}
	}

	// SETREC-15677: a recording a restart closed is asked about here, in the
	// same restore banner; the engine writes nothing until it is answered.
	async function _answerRecording(answer: 'continue' | 'stop'): Promise<void> {
		busy = true;
		try {
			await answerRecordingContinue(answer);
		} finally {
			busy = false;
		}
	}
</script>

{#if reloadResume.recording_continue !== null}
	<div
		class="reload-resume-banner recording-continue"
		role="alertdialog"
		aria-label="Continue recording from where you were?"
		data-testid="recording-continue-banner"
		class:below={reloadResume.offer !== null}
		use:selectorNode={{ id: bannerSelId('recording-continue'), kind: 'group', enabled: true }}
	>
		<span class="headline">Continue recording from where you were?</span>
		{#if reloadResume.offer === null && reloadResume.error !== null}
			<span class="error">{reloadResume.error}</span>
		{/if}
		<div class="sel-leaf" use:selectorNode={{ id: bannerLeafSelId('recording-continue', 'continue'), kind: 'leaf', enabled: true }}>
		<button
			type="button"
			class="resume"
			disabled={busy}
			title="Keep recording into the same set; the time it was off is marked in the set"
			data-testid="recording-continue-accept"
			onclick={() => void _answerRecording('continue')}
		>
			Continue
		</button>
		</div>
		<div class="sel-leaf" use:selectorNode={{ id: bannerLeafSelId('recording-continue', 'stop'), kind: 'leaf', enabled: true }}>
		<button
			type="button"
			class="dismiss"
			disabled={busy}
			title="Leave the set closed as it was saved when Open DJ shut down"
			data-testid="recording-continue-stop"
			onclick={() => void _answerRecording('stop')}
		>
			Stop
		</button>
		</div>
	</div>
{/if}

{#if reloadResume.offer !== null}
	<!-- #14559: a selector group while shown, one leaf per button, so Enter presses that button. -->
	<div
		class="reload-resume-banner"
		role="alert"
		data-testid="reload-resume-banner"
		use:selectorNode={{ id: bannerSelId('reload-resume'), kind: 'group', enabled: true }}
	>
		<span class="headline">
			{reloadResume.offer.decks.length === 1
				? `Deck ${reloadResume.offer.decks[0]} was playing before the reload and is stopped.`
				: `Decks ${reloadResume.offer.decks.join(', ')} were playing before the reload and are stopped.`}
			{#if reloadResume.auto_play_on}
				AutoPlay is on but cannot queue anything until a deck plays.
			{/if}
		</span>
		{#if reloadResume.error !== null}
			<span class="error">{reloadResume.error}</span>
		{/if}
		<div class="sel-leaf" use:selectorNode={{ id: bannerLeafSelId('reload-resume', 'resume'), kind: 'leaf', enabled: true }}>
		<button
			type="button"
			class="resume"
			disabled={busy}
			title="Start the stopped decks again; the first one takes master"
			data-testid="reload-resume-accept"
			onclick={_resume}
		>
			Resume {reloadResume.offer.decks.length === 1 ? 'deck' : `${reloadResume.offer.decks.length} decks`}
		</button>
		</div>
		<div class="sel-leaf" use:selectorNode={{ id: bannerLeafSelId('reload-resume', 'dismiss'), kind: 'leaf', enabled: true }}>
		<button
			type="button"
			class="dismiss"
			disabled={busy}
			title="Keep the decks stopped"
			data-testid="reload-resume-dismiss"
			onclick={dismissReloadResume}
		>
			Keep stopped
		</button>
		</div>
	</div>
{/if}

<style>
	/* Fixed, outside the grid, like the PLAY-08 stall banner: it must not reflow the decks. */
	.reload-resume-banner {
		position: fixed;
		top: var(--rb-topbar-h);
		left: 0;
		right: 0;
		z-index: 41;
		display: flex;
		align-items: baseline;
		justify-content: center;
		gap: 10px;
		flex-wrap: wrap;
		padding: 4px 10px;
		border-bottom: 1px solid color-mix(in srgb, var(--rb-orange) 65%, var(--rb-border));
		background: color-mix(in srgb, var(--rb-orange) 18%, var(--rb-panel));
		color: var(--rb-text);
		font-size: var(--rb-fs-label);
		line-height: 16px;
	}
	/* Both shown: the recording question sits under the deck offer, not on top of it. */
	.recording-continue.below {
		top: calc(var(--rb-topbar-h) + 25px);
	}
	.headline {
		font-weight: 600;
	}
	.error {
		color: var(--rb-red);
	}
	button {
		border: 1px solid var(--rb-border);
		border-radius: 3px;
		padding: 0 8px;
		background: var(--rb-panel-raised);
		color: var(--rb-text);
		font-size: var(--rb-fs-label);
		cursor: pointer;
	}
	.resume {
		font-weight: 600;
	}
	/* A selector leaf adds no box: the banner's flex row lays out its buttons as before. */
	.sel-leaf {
		display: contents;
	}
</style>
