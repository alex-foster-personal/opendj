/**
 * LINK-43 / LINK-44, live half: the turn button's state and the per-deck ON
 * AIR tag read from the real stores (linkSession, mixerState, deckStates), and
 * the agent hook `window.musicDjToolsLinkTurn` {status, switchTurn}.
 */
import { DECK_IDS, type DeckId } from '$lib/player/constants';
import { roomSpeakers } from '$lib/rb/link/room-speakers.svelte';
import { deckStates, mixerState } from '$lib/player/state.svelte';
import { crossfaderGain } from '$lib/sets/deck-audibility';
import { linkSession } from './link-session-state.svelte';
import { linkTempo } from './link-tempo-state.svelte';
import { deckOnAir, linkTurnButton, onAirTagShown, type TurnButton } from './link-turn';

/** Does the MIXER let `deck` through (loaded, fader up, crossfader open to its side)? Reactive in
 * $derived. Not ON AIR on its own: the room hears it only with Speakers on (LINK-111). */
export function deckIsOnAir(deck: DeckId): boolean {
	return deckOnAir(
		deckStates[deck].stable_id !== null,
		mixerState.channels[deck],
		mixerState.crossfader,
		crossfaderGain
	);
}

/** LINK-44 / WAVEOVL-01 / LINK-111: whether `deck` shows its ON AIR tag (deck header and big
 * waveform alike): the room hears it from this laptop (Speakers on and the mixer open), and
 * LINK is joined, so a solo set never shows it. */
export function deckShowsOnAirTag(deck: DeckId): boolean {
	return onAirTagShown(linkTempo.enabled || linkSession.enabled, roomSpeakers, deckIsOnAir(deck));
}

/** Every deck the mixer lets through right now, Speakers aside; several can be at once. */
export function mixerOpenDecks(): DeckId[] {
	return DECK_IDS.filter((deck) => deckIsOnAir(deck));
}

/** Every deck the room hears from this laptop right now (LINK-111: Speakers on and the mixer open). */
export function onAirDecks(): DeckId[] {
	return DECK_IDS.filter((deck) => onAirTagShown(true, roomSpeakers, deckIsOnAir(deck)));
}

export function currentTurnButton(): TurnButton | null {
	return linkTurnButton(linkSession);
}

/** Run the turn button's action through `takeOver`; throws with the reason when there is none. */
export async function switchLinkTurn(takeOver: () => Promise<unknown>): Promise<void> {
	const button = currentTurnButton();
	if (button === null) throw new Error('Join B2B Link first: there is no turn to switch.');
	if (button.action !== 'take_over') throw new Error(button.title);
	await takeOver();
}

/** Agent parity: the turn button and the derived ON AIR decks without the UI. */
export function installLinkTurnWindowHook(takeOver: () => Promise<unknown>): () => void {
	const hook = {
		version: 1,
		status: () => {
			const button = currentTurnButton();
			return {
				turn: button === null ? null : button.label === 'YOUR TURN' ? 'yours' : 'theirs',
				label: button?.label ?? null,
				can_switch: button?.action === 'take_over',
				title: button?.title ?? 'Join B2B Link first.',
				on_air_decks: onAirDecks(),
				mixer_open_decks: mixerOpenDecks(),
				speakers_on: roomSpeakers.known ? roomSpeakers.on : null
			};
		},
		switchTurn: () => switchLinkTurn(takeOver)
	};
	(window as unknown as { musicDjToolsLinkTurn?: typeof hook }).musicDjToolsLinkTurn = hook;
	return () => {
		delete (window as unknown as { musicDjToolsLinkTurn?: typeof hook }).musicDjToolsLinkTurn;
	};
}
