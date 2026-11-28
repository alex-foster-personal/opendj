// requirement: DECKUX-16904
// [if] cue_hold {deck, held} is missing from the union or the IPC validator, or the validator accepts a bad held [then] broken
// [if] held true on a paused deck does not jump to the cue then play [then] broken
// [if] held false after a hold does not return to the cue and pause [then] broken
// [if] held true on a playing or empty deck changes anything instead of refusing with a reason [then] broken
// [if] a release after the track ended, an unload or a reload mid-hold can leave the deck playing [then] broken
// [if] a CUE press shorter than CUE_HOLD_MS sends anything but today's cue click [then] broken
// [if] a longer press does not send cue_hold true then false, or a cancelled press clicks [then] broken
// [if] the CUE explainer still says there is no hold-to-preview [then] broken
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { before, beforeEach, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const SRC = fileURLToPath(new URL('../../src', import.meta.url));
const read = (rel) => readFileSync(`${SRC}/${rel}`, 'utf8');

let hold;
let ipc;
let rust;

before(async () => {
	hold = await loadTypeScriptModule('src/lib/rb/cue-hold.ts');
	ipc = await loadTypeScriptModule('src/lib/rb/performance-ipc.svelte.ts', {
		viteApiBase: 'http://127.0.0.1:9'
	});
	rust = await loadTypeScriptModule('src/lib/audio-engine/rust-mode.svelte.ts', {
		viteApiBase: 'http://127.0.0.1:9'
	});
});

/** A fake engine: pressCue toggles a playing deck to paused at the cue, play starts it. */
function fakePort(state) {
	const calls = [];
	return {
		calls,
		state,
		deckState: () => state,
		pressCue: async (deck) => {
			calls.push(['pressCue', deck]);
			if (state.playing) state.playing = false;
			state.position_ms = state.cue_ms ?? state.position_ms;
			state.cue_ms ??= state.position_ms;
		},
		play: async (deck) => {
			calls.push(['play', deck]);
			state.playing = true;
		}
	};
}

const pausedDeck = () => ({
	stable_id: 'track-a',
	playing: false,
	cue_ms: 8000,
	position_ms: 30000
});

beforeEach(() => hold?.resetCueHolds());

describe('cue_hold command', () => {
	test('CUE_HOLD_MS is the named 250 ms threshold', () => {
		assert.equal(hold.CUE_HOLD_MS, 250);
	});

	test('the validator accepts {type, deck, held} and rejects a missing, non-boolean or extra key', () => {
		assert.deepEqual(
			ipc.parsePerformanceCommandForTest({ type: 'cue_hold', deck: 2, held: true }),
			{
				type: 'cue_hold',
				deck: 2,
				held: true
			}
		);
		assert.deepEqual(
			ipc.parsePerformanceCommandForTest({ type: 'cue_hold', deck: 1, held: false }),
			{
				type: 'cue_hold',
				deck: 1,
				held: false
			}
		);
		assert.throws(() => ipc.parsePerformanceCommandForTest({ type: 'cue_hold', deck: 1 }), /held/);
		assert.throws(
			() => ipc.parsePerformanceCommandForTest({ type: 'cue_hold', deck: 1, held: 'yes' }),
			/held/
		);
		assert.throws(() =>
			ipc.parsePerformanceCommandForTest({ type: 'cue_hold', deck: 1, held: true, extra: 1 })
		);
	});

	test('held true on a paused deck jumps to the cue then plays; held false returns to the cue and pauses', async () => {
		const port = fakePort(pausedDeck());
		await hold.cueHoldStart(port, 1, 10);
		assert.deepEqual(port.calls, [
			['pressCue', 1],
			['play', 1]
		]);
		assert.equal(port.state.playing, true);
		assert.equal(hold.cueHoldActive(1), true);
		await hold.cueHoldStart(port, 1, 11);
		assert.equal(
			port.calls.length,
			2,
			'a repeated held true is a no-op, not a playing-deck refusal'
		);

		await hold.cueHoldRelease(port, 1, 20);
		assert.deepEqual(port.calls.at(-1), ['pressCue', 1]);
		assert.equal(port.state.playing, false);
		assert.equal(port.state.position_ms, 8000);
		assert.equal(hold.cueHoldActive(1), false);
	});

	test('held true on a playing deck is refused with a reason and changes nothing', async () => {
		const port = fakePort({ ...pausedDeck(), playing: true });
		await assert.rejects(hold.cueHoldStart(port, 2), /deck 2 is playing/);
		assert.deepEqual(port.calls, []);
		assert.equal(hold.cueHoldActive(2), false);
	});

	test('held true on an empty deck is refused with a reason and changes nothing', async () => {
		const port = fakePort({ ...pausedDeck(), stable_id: null });
		await assert.rejects(hold.cueHoldStart(port, 3), /Deck 3 is empty/);
		assert.deepEqual(port.calls, []);
		assert.equal(hold.cueHoldActive(3), false);
	});

	test('release after the track ended seeks to the cue and stays paused, never plays', async () => {
		const port = fakePort(pausedDeck());
		await hold.cueHoldStart(port, 1);
		port.state.playing = false;
		port.state.position_ms = 240000;
		await hold.cueHoldRelease(port, 1);
		assert.deepEqual(port.calls.slice(2), [['pressCue', 1]]);
		assert.equal(port.state.playing, false);
		assert.equal(port.state.position_ms, 8000);
	});

	test('release after an unload or a reload mid-hold does nothing', async () => {
		const unloaded = fakePort(pausedDeck());
		await hold.cueHoldStart(unloaded, 1);
		Object.assign(unloaded.state, { stable_id: null, playing: false });
		await hold.cueHoldRelease(unloaded, 1);
		assert.equal(unloaded.calls.length, 2);
		assert.equal(unloaded.state.playing, false);

		const reloaded = fakePort(pausedDeck());
		await hold.cueHoldStart(reloaded, 2);
		Object.assign(reloaded.state, { stable_id: 'track-b', playing: false });
		await hold.cueHoldRelease(reloaded, 2);
		assert.equal(reloaded.calls.length, 2);
		assert.equal(reloaded.state.playing, false);
		assert.equal(hold.cueHoldActive(2), false);
	});

	test('a release with no active hold is a no-op, never a click', async () => {
		const port = fakePort(pausedDeck());
		await hold.cueHoldRelease(port, 1);
		assert.deepEqual(port.calls, []);
	});

	test('a failed play during the hold start clears the hold and rethrows', async () => {
		const port = fakePort(pausedDeck());
		port.play = async () => {
			throw new Error('engine said no');
		};
		await assert.rejects(hold.cueHoldStart(port, 1), /engine said no/);
		assert.equal(hold.cueHoldActive(1), false);
	});
});

describe('CUE press gesture', () => {
	function recordingGesture() {
		const sent = [];
		const gesture = hold.cuePressGesture({
			click: async (t0) => void sent.push(['cue', t0]),
			hold: async (held, t0) => void sent.push(['cue_hold', held, t0])
		});
		return { sent, gesture };
	}

	test('a press shorter than CUE_HOLD_MS sends only the click, with the press stamp', async (t) => {
		t.mock.timers.enable({ apis: ['setTimeout'] });
		const { sent, gesture } = recordingGesture();
		gesture.down(100, true);
		t.mock.timers.tick(hold.CUE_HOLD_MS - 1);
		await gesture.up(349);
		t.mock.timers.tick(1000);
		assert.deepEqual(sent, [['cue', 100]]);
	});

	test('a press held CUE_HOLD_MS on a paused deck sends cue_hold true, then false on release', async (t) => {
		t.mock.timers.enable({ apis: ['setTimeout'] });
		const { sent, gesture } = recordingGesture();
		gesture.down(100, true);
		t.mock.timers.tick(hold.CUE_HOLD_MS);
		assert.deepEqual(sent, [['cue_hold', true, 100]]);
		await gesture.up(900);
		assert.deepEqual(sent, [
			['cue_hold', true, 100],
			['cue_hold', false, 900]
		]);
	});

	test('a long press on a playing deck stays a click (return to cue and pause)', async (t) => {
		t.mock.timers.enable({ apis: ['setTimeout'] });
		const { sent, gesture } = recordingGesture();
		gesture.down(100, false);
		t.mock.timers.tick(5000);
		await gesture.up(5100);
		assert.deepEqual(sent, [['cue', 100]]);
	});

	test('a cancelled pointer releases a hold but never clicks', async (t) => {
		t.mock.timers.enable({ apis: ['setTimeout'] });
		const { sent, gesture } = recordingGesture();
		gesture.down(100, true);
		await gesture.cancel(150);
		t.mock.timers.tick(1000);
		assert.deepEqual(sent, []);
		gesture.down(2000, true);
		t.mock.timers.tick(hold.CUE_HOLD_MS);
		await gesture.cancel(2600);
		await gesture.up(2601);
		assert.deepEqual(sent, [
			['cue_hold', true, 2000],
			['cue_hold', false, 2600]
		]);
	});
});

describe('cue_hold wiring', () => {
	test('the deck CUE button uses the gesture and its explainer describes the hold', () => {
		const cluster = read('lib/components/rb/deck/TransportCluster.svelte');
		assert.match(cluster, /import \{ cuePressGesture \} from '\$lib\/rb\/cue-hold'/);
		assert.match(cluster, /onpointerdown=\{cuePointerDown\}/);
		assert.doesNotMatch(cluster, /no hold-to-preview/);
		assert.match(cluster, /hold CUE to play from the cue; release returns to the cue and pauses/);
		const deck = read('lib/components/rb/Deck.svelte');
		assert.match(deck, /\{ type: 'cue_hold', deck: deckId, held \}/);
		assert.match(deck, /onCueHold=\{holdCue\}/);
	});

	test('the dispatcher routes cue_hold to the hold module, refuses only an empty hold start, and Rust mode refuses it by name', () => {
		const src = read('lib/rb/performance-ipc.svelte.ts');
		assert.match(
			src,
			/command\.type === 'cue_hold'\) \{\n\t\tif \(command\.held\) await cueHoldStart\(_cueHoldPort, command\.deck, pressT0Ms\);\n\t\telse await cueHoldRelease\(_cueHoldPort, command\.deck, pressT0Ms\);/
		);
		assert.match(
			src,
			/if \(command\.type === 'cue_hold' && command\.held\) _refuseEmptyDeckTransport\(command\.deck, 'cueing'\);/
		);
		assert.ok(rust.WEB_AUDIO_ONLY.has('cue_hold'));
	});
});
