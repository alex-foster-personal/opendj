// requirement: LINK-111
// requirement: LINK-43
// requirement: LINK-44
// requirement: LINK-107
// [if] it is YOUR TURN [then] the hover still says this laptop plays only its own ON AIR decks, never the other DJ's
// [if] this laptop leads the Link tempo [then] the one role button reads YOUR TURN, lit, and cannot hand back
// [if] this laptop follows [then] the button reads THEIR TURN and switching runs Take over
// [if] a loaded deck's channel fader is up and the crossfader is open to its side [then] the deck is ON AIR
// [if] the fader is down, the crossfader is parked on the other side, or the deck is empty [then] no ON AIR tag
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';
import { readFileSync } from 'node:fs';

import { loadTypeScriptModule } from './load-typescript.mjs';

let t;
let audibility;
before(async () => {
	t = await loadTypeScriptModule('src/lib/rb/link/link-turn.ts');
	audibility = await loadTypeScriptModule('src/lib/sets/deck-audibility.ts');
});

const JOINED = { enabled: true, connected: true, role: 'on_air' };

describe('LINK-43 turn button', () => {
	test('leading: YOUR TURN, lit, no action, and the title says how the turn passes', () => {
		const b = t.linkTurnButton(JOINED);
		assert.equal(b.label, 'YOUR TURN');
		assert.equal(b.lit, true);
		assert.equal(b.action, null);
		assert.match(b.title, /^Switch to their turn: ask the other DJ/);
	});
	test('following: THEIR TURN, unlit, switching is Take over', () => {
		const b = t.linkTurnButton({ ...JOINED, role: 'following' });
		assert.equal(b.label, 'THEIR TURN');
		assert.equal(b.lit, false);
		assert.equal(b.action, 'take_over');
		assert.match(b.title, /^Switch to your turn/);
	});
	test('not connected: no action either way; not joined: no button', () => {
		assert.equal(t.linkTurnButton({ ...JOINED, connected: false }).action, null);
		assert.equal(t.linkTurnButton({ ...JOINED, role: 'following', connected: false }).action, null);
		assert.equal(t.linkTurnButton({ ...JOINED, enabled: false }), null);
	});
	test('the switch glyph is right arrow over left arrow', () => {
		assert.equal(t.LINK_TURN_GLYPH, '⇄');
	});
});

describe('LINK-44 deck ON AIR from the mixer', () => {
	const gain = () => audibility.crossfaderGain;
	test('fader up, crossfader centred: ON AIR on any assignment', () => {
		for (const assign of ['A', 'B', 'THRU'])
			assert.equal(t.deckOnAir(true, { fader: 0.8, assign }, 0.5, gain()), true, assign);
	});
	test('control: fader down means no tag', () => {
		assert.equal(t.deckOnAir(true, { fader: 0, assign: 'THRU' }, 0.5, gain()), false);
	});
	test('crossfader parked on the other side closes the deck; THRU ignores it', () => {
		assert.equal(t.deckOnAir(true, { fader: 1, assign: 'A' }, 1, gain()), false);
		assert.equal(t.deckOnAir(true, { fader: 1, assign: 'B' }, 0, gain()), false);
		assert.equal(t.deckOnAir(true, { fader: 1, assign: 'A' }, 0, gain()), true);
		assert.equal(t.deckOnAir(true, { fader: 1, assign: 'THRU' }, 1, gain()), true);
	});
	test('an empty deck is never ON AIR, and several decks can be at once', () => {
		assert.equal(t.deckOnAir(false, { fader: 1, assign: 'THRU' }, 0.5, gain()), false);
		const decks = [
			{ fader: 1, assign: 'A' },
			{ fader: 0.6, assign: 'B' },
			{ fader: 0, assign: 'A' }
		];
		assert.deepEqual(
			decks.map((c) => t.deckOnAir(true, c, 0.5, gain())),
			[true, true, false]
		);
	});
	test('a non-finite mixer value is refused, never read as off', () => {
		assert.throws(
			() => t.deckOnAir(true, { fader: Number.NaN, assign: 'A' }, 0.5, gain()),
			RangeError
		);
	});
});

describe('LINK-111 ON AIR is what the room hears from this laptop', () => {
	const ON = { known: true, on: true };
	test('Speakers on, LINK joined, mixer open: ON AIR (control: the tag still shows)', () => {
		assert.equal(t.onAirTagShown(true, ON, true), true);
	});
	test('Speakers off or not known yet: no ON AIR, whatever the mixer says', () => {
		assert.equal(
			t.onAirTagShown(true, { known: true, on: false }, true),
			false,
			'if shown then ON AIR claims the room hears a laptop whose Speakers is off'
		);
		assert.equal(
			t.onAirTagShown(true, { known: false, on: true }, true),
			false,
			'if shown then an unknown Speakers reads as on'
		);
	});
	test('the mixer and LINK still gate it', () => {
		assert.equal(t.onAirTagShown(true, ON, false), false);
		assert.equal(t.onAirTagShown(false, ON, true), false, 'a solo set never shows it');
	});
	test('the turn hover says Speakers off or unknown plays nothing to the room', () => {
		assert.match(
			t.turnOutputNote([1], false, false),
			/Speakers is off, so this laptop plays none of its decks to the room/
		);
		assert.match(t.turnOutputNote([1], false, false), /deck 1 is up on its mixer/);
		assert.match(
			t.turnOutputNote([1], false, null),
			/Speakers setting is not known yet, so its room output is muted/
		);
		assert.match(
			t.turnOutputNote([1], false, true),
			/plays only its own deck 1 \(ON AIR on its mixer\)/,
			'control: Speakers on still names the deck'
		);
	});
});

describe('LINK-107 turn hover says what this laptop outputs', () => {
	test('names the ON AIR decks, none, and the demo', () => {
		assert.match(
			t.turnOutputNote([1], false, true),
			/plays only its own deck 1 \(ON AIR on its mixer\)/
		);
		assert.match(t.turnOutputNote([1, 2], false, true), /own decks 1, 2/);
		assert.match(
			t.turnOutputNote([1], false, true),
			/The other DJ's decks play from their laptop, never this one\./
		);
		assert.match(t.turnOutputNote([], false, true), /lets none of its decks through/);
		assert.match(
			t.turnOutputNote([2], true, true),
			/demo partner's decks make no sound on any laptop/
		);
		assert.match(
			t.turnOutputNote([2], true, true),
			/^The turn is who leads the Link tempo, not whose audio you hear\./
		);
	});
	test('the button uses it for its hover and aria label', () => {
		const button = readFileSync('src/lib/components/rb/link/LinkTurnButton.svelte', 'utf8');
		assert.match(
			button,
			/turnOutputNote\(mixerOpenDecks\(\), b2bDemo\.status\?\.active === true, roomSpeakers\.known \? roomSpeakers\.on : null\)/
		);
		assert.match(button, /\{title\}\s*aria-label=\{`\$\{button\.label\}\. \$\{title\}`\}/);
	});
});

// requirement: LINKAIR-01
// [if] a case in the shared conformance vectors [then] the page's instant local tag gives the engine's on_air, and the published gain is the vector's [else the two rules drift]
describe('LINKAIR-01: the local ON AIR tag conforms to the engine rule', () => {
	const vectors = JSON.parse(
		readFileSync(new URL('./fixtures/on-air-vectors.json', import.meta.url), 'utf8')
	);
	test('the epsilon is the one the vectors were written for', () => {
		assert.equal(t.ON_AIR_GAIN_EPSILON, vectors.epsilon);
	});

	for (const c of vectors.cases) {
		test(c.name, () => {
			const channel = { fader: c.fader, assign: c.assign };
			const gain = t.channelOnAirGain(channel, c.crossfader, audibility.crossfaderGain);
			assert.ok(Math.abs(gain - c.gain) < 1e-6, `published gain ${gain} vs vector ${c.gain}`);
			const mixerOn = t.deckOnAir(c.loaded, channel, c.crossfader, audibility.crossfaderGain);
			assert.equal(
				t.onAirTagShown(c.link_joined, { known: c.speakers_known, on: c.speakers_on }, mixerOn),
				c.on_air
			);
		});
	}
});
