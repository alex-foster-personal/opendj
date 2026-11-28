<script lang="ts">
	/**
	 * LINK-44 / LINK-111: the Pioneer-style ON AIR tag for one deck. Lit whenever the
	 * room hears the deck from this laptop: Speakers on, and the mixer lets it through
	 * (channel fader up, crossfader open to its side), read from the real state; several
	 * decks can be ON AIR at once, while LINK is joined. Renders nothing otherwise. --rb-red fill, --rb-on-red ink (4.99:1).
	 */
	import type { DeckId } from '$lib/player/constants';
	import { deckShowsOnAirTag } from '$lib/rb/link/link-turn.svelte';

	let { deck }: { deck: DeckId } = $props();
	// Shown only while LINK is joined: ON AIR tells two DJs which decks the room
	// hears; a solo set keeps its deck header as it was.
	const onAir = $derived(deckShowsOnAirTag(deck));
</script>

{#if onAir}
	<span
		class="on-air-tag"
		title={`Deck ${deck} is ON AIR: this laptop's Speakers is on, its channel fader is up and the crossfader is open to its side, so the room hears it from this laptop when it plays.`}
		data-testid="deck-on-air"
		data-deck={deck}>ON AIR</span
	>
{/if}

<style>
	.on-air-tag {
		display: inline-block;
		padding: 2px 4px;
		border-radius: 2px;
		background: var(--rb-red);
		color: var(--rb-on-red);
		font-family: var(--rb-font);
		font-size: var(--rb-fs-label);
		font-weight: 700;
		letter-spacing: 0.08em;
		line-height: 1;
		white-space: nowrap;
	}
</style>
