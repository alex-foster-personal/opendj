// Per-device MIDI deck offset (issue #10105, CTRL-16893): a second two-deck
// controller drives decks 3 and 4. Pure helpers in deck-offset.ts, plus the
// REAL initMidi() -> _dispatch -> _emit path over a fake MIDIAccess (same
// approach as midi-dispatch.test.mjs; its fake ports are copied, not imported).
//
// Regression lines (single-line format per CLAUDE.md):
//   if offsetAction does not move deck_play_toggle deck 1 to deck 3 at offset 2 then broken
//   if offsetAction returns a deck outside 1..4 instead of throwing then broken
//   if mixer_deck_pair_select loses its pair, or a no-deck action changes, then broken
//   if offsetLedTrigger / offsetMeterOutput do not shift their deck then broken
//   if a FLX10 map (binds deck 4) accepts offset 2 then broken
//   if a FLX4 set to decks 3-4 plays deck 1 then broken
//   if the learn log for that press does not read 'Play (deck 3)' then broken
//   if the FLX4 deck-1 PLAY LED does not follow deck 3 playing then broken
//   if a refused FLX10 dispatches anything but its native deck then broken

import assert from 'node:assert/strict';
import { after, afterEach, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));

let vite;
let offsets; // $lib/rb/midi/deck-offset.ts
let webmidi;
let flx4;
let flx10;
let glue;
let audioEngine;
let prefs;
let format; // $lib/components/rb/midi/midi-format.ts

function _fakeInput(id, name, manufacturer) {
	return { id, name, manufacturer, state: 'connected', onmidimessage: null };
}

function _fakeOutput(id, name) {
	return {
		id,
		name,
		state: 'connected',
		sent: [],
		send(bytes) {
			this.sent.push([...bytes]);
		}
	};
}

const flx4In = _fakeInput('flx4-in', 'DDJ-FLX4', 'Pioneer DJ');
const flx4Out = _fakeOutput('flx4-out', 'DDJ-FLX4');
const flxIn = _fakeInput('flx-in', 'DDJ-FLX10', 'AlphaTheta');
const flxOut = _fakeOutput('flx-out', 'DDJ-FLX10');

const fakeAccess = {
	inputs: new Map([
		[flx4In.id, flx4In],
		[flxIn.id, flxIn]
	]),
	outputs: new Map([
		[flx4Out.id, flx4Out],
		[flxOut.id, flxOut]
	]),
	onstatechange: null
};

function wire(input, status, d1, d2) {
	assert.notEqual(input.onmidimessage, null, `${input.name} got no onmidimessage listener`);
	input.onmidimessage({ data: Uint8Array.of(status, d1, d2) });
}

const actions = [];

before(async () => {
	vite = await createServer({
		root: FRONTEND_ROOT,
		configFile: false,
		appType: 'custom',
		logLevel: 'silent',
		server: { middlewareMode: true, watch: null },
		plugins: [svelte()],
		resolve: {
			alias: { $lib: resolve(FRONTEND_ROOT, 'src/lib') },
			conditions: ['browser']
		}
	});
	offsets = await vite.ssrLoadModule('/src/lib/rb/midi/deck-offset.ts');
	webmidi = await vite.ssrLoadModule('/src/lib/rb/midi/webmidi.svelte.ts');
	flx4 = await vite.ssrLoadModule('/src/lib/rb/midi/maps/ddj-flx4.ts');
	flx10 = await vite.ssrLoadModule('/src/lib/rb/midi/maps/ddj-flx10.ts');
	glue = await vite.ssrLoadModule('/src/lib/rb/midi/action-glue.svelte.ts');
	audioEngine = await vite.ssrLoadModule('/src/lib/rb/audio-engine.svelte.ts');
	prefs = await vite.ssrLoadModule('/src/lib/rb/prefs.svelte.ts');
	format = await vite.ssrLoadModule('/src/lib/components/rb/midi/midi-format.ts');

	const request = async () => fakeAccess;
	try {
		globalThis.navigator.requestMIDIAccess = request;
	} catch {
		Object.defineProperty(globalThis, 'navigator', {
			value: { requestMIDIAccess: request },
			configurable: true
		});
	}

	webmidi._resetMidiForTests();
	webmidi.registerDeviceMap(flx4.FLX4_MAP);
	webmidi.registerDeviceMap(flx10.FLX10_MAP);
	webmidi.registerActionHandler((action, value, deviceId) => {
		actions.push({ action, value, deviceId });
	});
	await webmidi.initMidi();
});

afterEach(() => {
	prefs.uiPrefs.midi_deck_offsets = {};
	for (const deck of [1, 2, 3, 4]) audioEngine.deckStates[deck].playing = false;
});

after(async () => {
	try {
		webmidi?._resetMidiForTests();
	} finally {
		await vite?.close();
	}
});

// -------------------------------------------------------------- pure helpers

test('offsetAction shifts deck fields, returns the input at 0, throws outside 1..4', () => {
	const play = { type: 'deck_play_toggle', deck: 1 };
	assert.deepEqual(offsets.offsetAction(play, 2), { type: 'deck_play_toggle', deck: 3 });
	assert.equal(offsets.offsetAction(play, 0), play);
	assert.deepEqual(play, { type: 'deck_play_toggle', deck: 1 }, 'input is never mutated');
	assert.throws(() => offsets.offsetAction({ type: 'deck_cue', deck: 3 }, 2), RangeError);
	assert.deepEqual(
		offsets.offsetAction({ type: 'mixer_channel', deck: 2, target: 'eq', band: 'low' }, 2),
		{ type: 'mixer_channel', deck: 4, target: 'eq', band: 'low' }
	);
});

test('offsetAction keeps the deck pair, and leaves no-deck actions unchanged', () => {
	assert.deepEqual(
		offsets.offsetAction({ type: 'mixer_deck_pair_select', pair: '2-4', deck: 2 }, 2),
		{ type: 'mixer_deck_pair_select', pair: '2-4', deck: 4 }
	);
	const toggle = { type: 'mixer_deck_pair_select', pair: '1-3' };
	assert.equal(offsets.offsetAction(toggle, 2), toggle);
	const crossfader = { type: 'mixer_global', target: 'crossfader' };
	assert.equal(offsets.offsetAction(crossfader, 2), crossfader);
	const shift = { type: 'shift_modifier' };
	assert.equal(offsets.offsetAction(shift, 2), shift);
});

test('offsetLedTrigger and offsetMeterOutput shift their deck', () => {
	assert.deepEqual(offsets.offsetLedTrigger({ kind: 'deck_playing', deck: 1 }, 2), {
		kind: 'deck_playing',
		deck: 3
	});
	const shiftHeld = { kind: 'shift_held' };
	assert.equal(offsets.offsetLedTrigger(shiftHeld, 2), shiftHeld);
	const meter = { deck: 2, out: { ch: 1, cc: 2, maxValue: 127 } };
	assert.equal(offsets.offsetMeterOutput(meter, 2).deck, 4);
	assert.throws(() => offsets.offsetMeterOutput({ ...meter, deck: 4 }, 2), RangeError);
});

test('resolveDeckOffset accepts a two-deck map and refuses a map that binds deck 4', () => {
	assert.equal(offsets.mapMaxDeck(flx4.FLX4_MAP), 2);
	assert.deepEqual(offsets.resolveDeckOffset(2, 2, 'Pioneer DJ'), { offset: 2, refusal: null });
	assert.equal(offsets.mapMaxDeck(flx10.FLX10_MAP), 4);
	const refused = offsets.resolveDeckOffset(2, 4, 'Pioneer DJ');
	assert.equal(refused.offset, 0);
	assert.match(refused.refusal, /Pioneer DJ map already binds deck 4/);
	assert.deepEqual(offsets.resolveDeckOffset(0, 4, 'Pioneer DJ'), { offset: 0, refusal: null });
});

// ------------------------------------------------------------- live dispatch

test('MidiDeviceInfo carries each map max deck for the device row', () => {
	const byId = new Map(webmidi.midiState.devices.map((d) => [d.id, d]));
	assert.equal(byId.get('flx4-in').maxDeck, 2);
	assert.equal(byId.get('flx-in').maxDeck, 4);
});

test('FLX4 with offset 2 plays deck 3 and the learn log reads Play (deck 3)', () => {
	assert.equal(webmidi.getDeviceDeckOffset('flx4-in'), 0);
	prefs.uiPrefs.midi_deck_offsets = { 'DDJ-FLX4': 2 };
	assert.equal(webmidi.getDeviceDeckOffset('flx4-in'), 2);
	assert.equal(webmidi.getDeviceDeckOffsetRefusal('flx4-in'), null);
	const n = actions.length;
	// [PDF] 1-1 PLAY/PAUSE deck 1: Note On ch 1, note 11.
	wire(flx4In, 0x90, 0x0b, 0x7f);
	assert.equal(actions.length, n + 1);
	assert.deepEqual(actions[n].action, { type: 'deck_play_toggle', deck: 3 });
	assert.equal(format.friendlyLabel(webmidi.learnLog[0].action), 'Play (deck 3)');
	// Back to decks 1-2 takes effect on the next message, no re-resolve.
	prefs.uiPrefs.midi_deck_offsets = {};
	wire(flx4In, 0x90, 0x0b, 0x7f);
	assert.deepEqual(actions[n + 1].action, { type: 'deck_play_toggle', deck: 1 });
});

test('FLX4 with offset 2 lights its deck-1 PLAY LED on deck 3 playing, not deck 1', () => {
	const playRule = flx4.FLX4_MAP.leds.find(
		(r) => r.trigger.kind === 'deck_playing' && r.trigger.deck === 1
	);
	assert.ok(playRule, 'FLX4 map declares a deck 1 PLAY LED');
	const playLed = (deviceId) =>
		glue
			.midiLedFeedback(webmidi.getDeviceMap(deviceId), deviceId)
			.find((o) => o.ch === playRule.out.ch && o.note === playRule.out.note);
	prefs.uiPrefs.midi_deck_offsets = { 'DDJ-FLX4': 2 };
	audioEngine.deckStates[3].playing = true;
	assert.equal(playLed('flx4-in').velocity, playRule.out.velocityOn);
	audioEngine.deckStates[3].playing = false;
	audioEngine.deckStates[1].playing = true;
	assert.equal(playLed('flx4-in').velocity, playRule.out.velocityOff);
	// Without a device id (practice replica) the native deck drives the LED.
	const replica = glue
		.midiLedFeedback(flx4.FLX4_MAP)
		.find((o) => o.ch === playRule.out.ch && o.note === playRule.out.note);
	assert.equal(replica.velocity, playRule.out.velocityOn);
});

test('meters for an offset device read the shifted deck', () => {
	prefs.uiPrefs.midi_deck_offsets = { 'DDJ-FLX4': 2 };
	const offset = webmidi.getDeviceDeckOffset('flx4-in');
	const meter = { deck: 1, out: { ch: 1, cc: 2, maxValue: 127 } };
	assert.equal(offsets.offsetMeterOutput(meter, offset).deck, 3);
});

test('FLX10 asked for decks 3-4 is refused, forced to 0, and keeps its native decks', () => {
	prefs.uiPrefs.midi_deck_offsets = { 'DDJ-FLX10': 2 };
	assert.equal(webmidi.getDeviceDeckOffset('flx-in'), 0);
	assert.match(webmidi.getDeviceDeckOffsetRefusal('flx-in'), /already binds deck 4/);
	const n = actions.length;
	wire(flxIn, 0x90, 0x0b, 0x7f);
	assert.deepEqual(actions[n].action, { type: 'deck_play_toggle', deck: 1 });
});
