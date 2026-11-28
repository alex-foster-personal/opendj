// Denon DJ MC6000MK2 map acceptance at the production map/registry boundary.
//
//   if registerDeviceMap(DENON_MC6000MK2_MAP) throws then broken
//   if nameMatch misses "MC6000MK2" or matches the original "DN-MC6000" then broken
//   if play/cue/sync/hot cue/loop notes drift from the owner's manual chart then broken
//   if deck layers 1/3/2/4 do not ride channels 1/2/3/4 then broken
//   if mixer strips CH1-4 drift from chart rows #108-#127 then broken
//   if the jog does not decode relative centred on 0x40 then broken
//   if FX units bind instead of hint then broken

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));

let vite;
let webmidi;
let mc6000;
let registry;

before(async () => {
	vite = await createServer({
		root: FRONTEND_ROOT,
		configFile: false,
		appType: 'custom',
		logLevel: 'silent',
		server: { middlewareMode: true, watch: null },
		plugins: [svelte()],
		resolve: { alias: { $lib: resolve(FRONTEND_ROOT, 'src/lib') }, conditions: ['browser'] }
	});
	webmidi = await vite.ssrLoadModule('/src/lib/rb/midi/webmidi.svelte.ts');
	mc6000 = await vite.ssrLoadModule('/src/lib/rb/midi/maps/denon-mc6000mk2.ts');
	registry = await vite.ssrLoadModule('/src/lib/rb/midi/maps/index.ts');
});

after(async () => {
	await vite.close();
});

const MAP = () => mc6000.DENON_MC6000MK2_MAP;

function binding(ch, kind, id) {
	return MAP().bindings.find(
		(candidate) =>
			candidate.source.ch === ch && candidate.source.kind === kind && candidate.source.id === id
	);
}

function hint(ch, kind, id) {
	return MAP().hints?.find(
		(candidate) =>
			candidate.source.ch === ch && candidate.source.kind === kind && candidate.source.id === id
	);
}

const DECK_CH = { 1: 1, 3: 2, 2: 3, 4: 4 };

// [deck, CUE MIXER note, INPUT LEVEL, EQ HIGH, EQ MID, EQ LOW, FADER]
const STRIPS = [
	[1, 0x01, 0x01, 0x02, 0x03, 0x04, 0x05],
	[2, 0x02, 0x07, 0x08, 0x09, 0x0a, 0x0b],
	[3, 0x05, 0x0c, 0x0d, 0x0e, 0x0f, 0x10],
	[4, 0x07, 0x11, 0x12, 0x13, 0x14, 0x15]
];

test('map registers and appears in DEVICE_MAP_REGISTRY', () => {
	webmidi._resetMidiForTests();
	webmidi.registerDeviceMap(MAP());
	assert.ok(registry.DEVICE_MAP_REGISTRY.includes(MAP()));
	assert.equal(registry.DEVICE_MAP_REGISTRY.filter((m) => m === MAP()).length, 1);
	webmidi._resetMidiForTests();
});

test('nameMatch takes the MK2 and not the original MC6000', () => {
	const re = new RegExp(MAP().nameMatch, 'i');
	for (const ok of ['MC6000MK2', 'DENON DJ MC6000MK2', 'MC6000 MK2 MIDI 1']) {
		assert.ok(re.test(ok), `expected match: ${ok}`);
	}
	for (const bad of ['DN-MC6000', 'DENON DN-MC6000 MIDI 1', 'MC7000']) {
		assert.equal(re.test(bad), false, `expected no match: ${bad}`);
	}
	webmidi._resetMidiForTests();
	registry._resetMapsRegistryForTests();
	registry.registerAllDeviceMaps();
	assert.equal(webmidi.resolveMapForPort('DENON DJ MC6000MK2')?.nameMatch, MAP().nameMatch);
	webmidi._resetMidiForTests();
	registry._resetMapsRegistryForTests();
});

test('deck layers ride channels 1/2/3/4 for decks 1/3/2/4', () => {
	assert.deepEqual({ ...mc6000.DENON_MC6000MK2_DECK_CHANNEL }, DECK_CH);
	for (const [deckText, ch] of Object.entries(DECK_CH)) {
		const deck = Number(deckText);
		assert.deepEqual(binding(ch, 'note', 0x43).action, { type: 'deck_play_toggle', deck });
		assert.deepEqual(binding(ch, 'note', 0x42).action, { type: 'deck_cue', deck });
		assert.deepEqual(binding(ch, 'note', 0x6b).action, { type: 'deck_sync_toggle', deck });
	}
});

test('hot cues, loops, bend, deck change and load per deck', () => {
	const deckChange = { 1: 0x03, 2: 0x08, 3: 0x09, 4: 0x0a };
	const load = { 1: 0x62, 3: 0x62, 2: 0x63, 4: 0x63 };
	for (const [deckText, ch] of Object.entries(DECK_CH)) {
		const deck = Number(deckText);
		[0x17, 0x18, 0x19, 0x20].forEach((id, i) => {
			assert.deepEqual(binding(ch, 'note', id).action, {
				type: 'deck_hot_cue',
				deck,
				slot: 'ABCD'[i]
			});
		});
		assert.deepEqual(binding(ch, 'note', 0x37).action, { type: 'deck_loop_in', deck });
		assert.deepEqual(binding(ch, 'note', 0x39).action, { type: 'deck_loop_out', deck });
		assert.deepEqual(binding(ch, 'note', 0x1d).action, { type: 'deck_auto_loop_toggle', deck });
		assert.deepEqual(binding(ch, 'note', 0x69).action, {
			type: 'deck_loop_scale',
			deck,
			factor: 0.5
		});
		assert.deepEqual(binding(ch, 'note', 0x6a).action, {
			type: 'deck_loop_scale',
			deck,
			factor: 2
		});
		assert.deepEqual(binding(ch, 'note', 0x0d).action, {
			type: 'deck_tempo_nudge',
			deck,
			direction: -1
		});
		assert.deepEqual(binding(ch, 'note', 0x0c).action, {
			type: 'deck_tempo_nudge',
			deck,
			direction: 1
		});
		assert.deepEqual(binding(ch, 'note', deckChange[deck]).action, {
			type: 'mixer_deck_pair_select',
			pair: deck % 2 === 1 ? '1-3' : '2-4',
			deck
		});
		assert.deepEqual(binding(ch, 'note', load[deck]).action, { type: 'browse_load', deck });
	}
});

test('jog CCs relative centred and pitch on the pitchbend message', () => {
	for (const [deckText, ch] of Object.entries(DECK_CH)) {
		const deck = Number(deckText);
		for (const ccId of [0x51, 0x52]) {
			const b = binding(ch, 'cc', ccId);
			assert.equal(b.relative, true);
			assert.equal(b.relativeCentered, true);
			assert.deepEqual(b.action, { type: 'deck_jog', deck });
		}
		assert.deepEqual(binding(ch, 'pitchbend', 0).action, {
			type: 'deck_pitch',
			deck,
			lsbOffset: null
		});
	}
});

test('mixer strips, crossfader, master, phones and browse on channel 1', () => {
	for (const [deck, cue, level, high, mid, low, fader] of STRIPS) {
		assert.deepEqual(binding(1, 'note', cue).action, { type: 'channel_cue', deck });
		assert.deepEqual(binding(1, 'cc', level).action, {
			type: 'mixer_channel',
			deck,
			target: 'trim'
		});
		for (const [cc, band] of [
			[high, 'high'],
			[mid, 'mid'],
			[low, 'low']
		]) {
			assert.deepEqual(binding(1, 'cc', cc).action, {
				type: 'mixer_channel',
				deck,
				target: 'eq',
				band
			});
		}
		assert.deepEqual(binding(1, 'cc', fader).action, {
			type: 'mixer_channel',
			deck,
			target: 'fader'
		});
	}
	assert.deepEqual(binding(1, 'cc', 0x16).action, { type: 'mixer_global', target: 'crossfader' });
	assert.deepEqual(binding(1, 'cc', 0x19).action, { type: 'mixer_global', target: 'master' });
	assert.deepEqual(binding(1, 'cc', 0x43).action, { type: 'headphone_mix' });
	assert.deepEqual(binding(1, 'cc', 0x44).action, { type: 'headphone_level' });
	const browse = binding(1, 'cc', 0x54);
	assert.deepEqual(browse.action, { type: 'browse_encoder' });
	assert.equal(browse.relative, true);
});

test('FX units, filter and deck toggles stay hints only', () => {
	for (const id of [0x55, 0x56, 0x57, 0x58, 0x59, 0x5a, 0x5b, 0x5c, 0x65, 0x66]) {
		assert.equal(binding(1, 'cc', id), undefined);
		assert.ok(hint(1, 'cc', id), `expected cc hint ${id}`);
	}
	for (const id of [0x12, 0x13, 0x15, 0x46, 0x47, 0x16, 0x1e, 0x58, 0x5f]) {
		assert.equal(binding(1, 'note', id), undefined);
		assert.ok(hint(1, 'note', id), `expected note hint ${id}`);
	}
	for (const [deckText, ch] of Object.entries(DECK_CH)) {
		for (const id of [0x04, 0x06, 0x50, 0x51, 0x56, 0x21]) {
			assert.ok(hint(ch, 'note', id), `expected deck ${deckText} hint ${id}`);
		}
	}
});

test('hygiene: channels 1-4 only, unique sources, no leds', () => {
	const boundKeys = new Set();
	for (const b of MAP().bindings) {
		assert.ok([1, 2, 3, 4].includes(b.source.ch));
		const key = `${b.source.ch}:${b.source.kind}:${b.source.id}`;
		assert.ok(!boundKeys.has(key), `duplicate binding ${key}`);
		boundKeys.add(key);
	}
	const hintKeys = new Set();
	for (const h of MAP().hints ?? []) {
		const key = `${h.source.ch}:${h.source.kind}:${h.source.id}`;
		assert.ok(!hintKeys.has(key), `duplicate hint ${key}`);
		assert.ok(!boundKeys.has(key), `hint collides with binding ${key}`);
		hintKeys.add(key);
	}
	assert.equal(MAP().leds, undefined);
});
