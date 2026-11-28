<script lang="ts">
	/**
	 * LINK-22: one deck's Link badge (LINK off / LEADS / LOCKED, from
	 * `deckLinkBadge`) and the 4-3-2-1 countdown next to play while a quantized
	 * start is armed on this deck. The countdown's rAF loop runs only while this
	 * deck is armed and writes $state only when the beat count changes.
	 */
	import { linkBeatNow } from '$lib/rb/link/link-beat-now';
	import { linkSession } from '$lib/rb/link/link-session-state.svelte';
	import {
		countdownTitle,
		deckLinkBadge,
		linkArmTitle,
		quantizedCountdown
	} from '$lib/rb/link/link-view';

	let { deckId }: { deckId: number } = $props();

	// LOCKED / LEADS sit on the store's `lockedDeck` (the deck the session drives).
	const badge = $derived(deckLinkBadge(linkSession, deckId, null));
	const armedHere = $derived(
		linkSession.armed !== null && linkSession.armed.deck === deckId ? linkSession.armed : null
	);
	const armedAt = $derived(armedHere?.atBeat ?? null);
	// LINK-115: before the start is placed (grid on its way, tempo being set) the deck says it is waiting.
	const waitingTitle = $derived(
		armedHere !== null && armedHere.atBeat === null ? linkArmTitle(armedHere) : null
	);

	let countdown = $state<number | null>(null);

	$effect(() => {
		const at = armedAt;
		if (at === null) {
			countdown = null;
			return;
		}
		const q = linkSession.quantum;
		let raf = requestAnimationFrame(function countdownFrame(now) {
			const next = quantizedCountdown(linkBeatNow(now), at, q);
			if (next !== countdown) countdown = next;
			raf = requestAnimationFrame(countdownFrame);
		});
		return () => cancelAnimationFrame(raf);
	});
</script>

{#if badge.visible}
	<span
		class="deck-link-badge tone-{badge.tone}"
		title={badge.title}
		data-testid={`link-badge-deck-${deckId}`}>{badge.label}</span
	>
{/if}
{#if waitingTitle !== null}
	<span
		class="deck-link-countdown waiting"
		title={waitingTitle}
		data-testid={`link-arm-waiting-deck-${deckId}`}>WAIT</span
	>
{/if}
{#if countdown !== null}
	<span
		class="deck-link-countdown"
		title={countdownTitle(countdown)}
		data-testid={`link-countdown-deck-${deckId}`}>{countdown}</span
	>
{/if}

<style>
	.deck-link-badge {
		font-family: var(--rb-font);
		font-size: 8px;
		font-weight: 600;
		letter-spacing: 0.06em;
		padding: 2px 4px;
		border-radius: 2px;
		border: 1px solid currentColor;
		line-height: 1;
		white-space: nowrap;
	}
	.tone-ok {
		color: var(--rb-link-ok);
	}
	.tone-warn {
		color: var(--rb-link-warn);
	}
	.tone-bad {
		color: var(--rb-link-bad);
	}
	.tone-off {
		color: var(--rb-link-off);
	}
	.deck-link-countdown {
		font-family: var(--rb-font);
		font-size: 16px;
		font-weight: 800;
		line-height: 1;
		color: var(--rb-link-warn);
		font-variant-numeric: tabular-nums;
	}
	.deck-link-countdown.waiting {
		font-size: 9px;
		letter-spacing: 0.06em;
	}
</style>
