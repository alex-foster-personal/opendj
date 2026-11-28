/**
 * LINK-43 turn button and LINK-44 deck ON AIR tag, pure half (the maintainer, Sat 10 Oct
 * 2026, 20:37 BST): the leading role reads YOUR TURN, the following role THEIR
 * TURN, on ONE button with a switch glyph; ON AIR moves to the decks, Pioneer
 * style, lit on every deck the mixer lets through. No Svelte, no DOM.
 */
import type { CrossfaderAssign } from '../mixer-types';
import type { LinkRole } from './link-session-state.svelte';

/** Right arrow over left arrow (U+21C4), the switch glyph on the button's right. */
export const LINK_TURN_GLYPH = '⇄';

export interface TurnView {
	enabled: boolean;
	connected: boolean;
	role: LinkRole;
}

export interface TurnButton {
	label: 'YOUR TURN' | 'THEIR TURN';
	/** Lit while this laptop leads. */
	lit: boolean;
	/** Only the following laptop can switch: Take over. */
	action: 'take_over' | null;
	title: string;
}

/** Null until B2B Link is joined (no button). */
export function linkTurnButton(view: TurnView): TurnButton | null {
	if (!view.enabled) return null;
	const leading = view.role === 'on_air';
	if (!view.connected) {
		return {
			label: leading ? 'YOUR TURN' : 'THEIR TURN',
			lit: false,
			action: null,
			title: 'Switching turns needs a connected Link session.'
		};
	}
	if (leading) {
		return {
			label: 'YOUR TURN',
			lit: true,
			action: null,
			// link-session has no hand-back to a peer (Link has no master to pass): the other DJ takes their turn.
			title:
				'Switch to their turn: ask the other DJ to take their turn. This laptop leads the Link tempo and bar until then.'
		};
	}
	return {
		label: 'THEIR TURN',
		lit: false,
		action: 'take_over',
		title:
			'Switch to your turn: this laptop takes the lead, the session follows its master deck and bar 1, and any running tempo ramp stops.'
	};
}

/** Linear gain under which a channel counts as closed (-80 dBFS, as deck-audibility). */
export const ON_AIR_GAIN_EPSILON = 1e-4;

export interface OnAirChannel {
	fader: number;
	assign: CrossfaderAssign;
}

/**
 * Pioneer ON AIR: a loaded deck whose channel fader is up and whose crossfader
 * side is open. Master volume and play state do not matter (the CDJ lights it
 * from the mixer alone). `crossfaderGain` is the engine's own law, injected.
 */
export function deckOnAir(
	loaded: boolean,
	channel: OnAirChannel,
	crossfader: number,
	crossfaderGain: (assign: CrossfaderAssign, x: number) => number
): boolean {
	if (!loaded) return false;
	return channelOnAirGain(channel, crossfader, crossfaderGain) >= ON_AIR_GAIN_EPSILON;
}

/** LINKAIR-01: the gain the mixer lets through for a channel (fader x the crossfader law). The
 * ui-mirror publishes it as `mixer.channels[n].on_air_gain`, so the engine's ON AIR rule
 * (apps/b2b_session/on_air.py) needs no copy of the law. */
export function channelOnAirGain(
	channel: OnAirChannel,
	crossfader: number,
	crossfaderGain: (assign: CrossfaderAssign, x: number) => number
): number {
	if (!Number.isFinite(channel.fader) || !Number.isFinite(crossfader)) {
		throw new RangeError(
			`ON AIR: fader and crossfader must be finite, got ${channel.fader} / ${crossfader}`
		);
	}
	return channel.fader * crossfaderGain(channel.assign, crossfader);
}

/** What this laptop applies for its Speakers switch (B2BROOM-01): `known` is false until the
 * engine answered, and an unknown switch is muted. */
export interface SpeakersView {
	known: boolean;
	on: boolean;
}

/**
 * LINK-111 (re-review P2-7, Mon 12 Oct 2026): ON AIR on a local deck means the ROOM hears it
 * from this laptop. That takes LINK joined (a solo set never shows it), this laptop's Speakers
 * on (known; unknown is muted), and the mixer letting the deck through (`deckOnAir`). Who leads
 * the Link tempo is a different thing and reads LEADS / FOLLOWING, never ON AIR.
 */
export function onAirTagShown(
	linkJoined: boolean,
	speakers: SpeakersView,
	mixerOnAir: boolean
): boolean {
	return linkJoined && speakers.known && speakers.on && mixerOnAir;
}

function _deckList(decks: readonly number[]): string {
	return `deck${decks.length === 1 ? '' : 's'} ${decks.join(', ')}`;
}

/**
 * LINK-107 (the maintainer, Mon 12 Oct 2026: "it's my turn, but I can only hear my track"): YOUR /
 * THEIR TURN is who leads the Link tempo, not whose audio this laptop plays. The turn
 * button's hover says what THIS laptop lets through: its mixer's open decks
 * (`mixerOpenDecks()`) and, LINK-111, its Speakers switch (`speakersOn`, null until known),
 * and that the other DJ's decks never play from here.
 */
export function turnOutputNote(
	mixerOpenDecks: readonly number[],
	demo: boolean,
	speakersOn: boolean | null
): string {
	const theirs = demo
		? "The demo partner's decks make no sound on any laptop."
		: "The other DJ's decks play from their laptop, never this one.";
	const mixer =
		mixerOpenDecks.length === 0
			? 'no deck is up on its mixer'
			: `${_deckList(mixerOpenDecks)} ${mixerOpenDecks.length === 1 ? 'is' : 'are'} up on its mixer`;
	let ours: string;
	if (speakersOn === null) {
		ours = `This laptop's Speakers setting is not known yet, so its room output is muted (${mixer}).`;
	} else if (!speakersOn) {
		ours = `Speakers is off, so this laptop plays none of its decks to the room (${mixer}).`;
	} else if (mixerOpenDecks.length === 0) {
		ours =
			'This laptop lets none of its decks through right now (no loaded deck has its fader up and crossfader open).';
	} else {
		ours = `This laptop plays only its own ${_deckList(mixerOpenDecks)} (ON AIR on its mixer).`;
	}
	return `The turn is who leads the Link tempo, not whose audio you hear. ${ours} ${theirs}`;
}
