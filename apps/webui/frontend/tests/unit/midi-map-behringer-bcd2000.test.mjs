// requirement: MIDI-16857
// Behringer BCD2000 map (behringer-bcd2000.ts): wires from [CHART] manual chapter 6 only.
//
// Regression lines:
//   if registerDeviceMap(BEHRINGER_BCD2000_MAP) throws then broken
//   if a bound or hinted wire is absent from the 57-row chart allowlist then broken
//   if nameMatch misses BCD2000 or hits BCD3000 / CMD units then broken
//   if play, cue, sync, faders, crossfader or jogs drift from chapter 6 then broken
//   if an FX CONTROL wire is bound instead of hinted then broken

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));

const DECKS = [1, 2];

/** Hand-typed [CHART] input rows (57): Table 6.4 notes 0-36, Tables 6.1-6.3 CCs 0-19. */
function chartAllowlist() {
	return new Set([
		...Array.from({ length: 37 }, (_, i) => `1:note:${i}`),
		...Array.from({ length: 20 }, (_, i) => `1:cc:${i}`)
	]);
}

let vite;
let webmidi;
let mapModule;
let registry;

const sourceKey = (s) => `${s.ch}:${s.kind}:${s.id}`;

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
	webmidi = await vite.ssrLoadModule('/src/lib/rb/midi/webmidi.svelte.ts');
	mapModule = await vite.ssrLoadModule('/src/lib/rb/midi/maps/behringer-bcd2000.ts');
	registry = await vite.ssrLoadModule('/src/lib/rb/midi/maps/index.ts');
});

after(async () => {
	await vite.close();
});

const MAP = () => mapModule.BEHRINGER_BCD2000_MAP;

function theBinding(pred) {
	const hits = MAP().bindings.filter(pred);
	assert.equal(hits.length, 1, `expected exactly 1 binding, got ${hits.length}`);
	return hits[0];
}

test('bindings and hints cover the 57-row chart allowlist exactly with no duplicates', () => {
	const allow = chartAllowlist();
	assert.equal(allow.size, 57);
	const seen = new Set();
	const all = [...MAP().bindings.map((b) => b.source), ...MAP().hints.map((h) => h.source)];
	for (const s of all) {
		const key = sourceKey(s);
		assert.ok(allow.has(key), `wire missing from chart: ${key}`);
		assert.ok(!seen.has(key), `duplicate wire ${key}`);
		seen.add(key);
	}
	assert.deepEqual(seen, allow);
});

test('binding and hint counts, empty leds and hardware_confirmed false', () => {
	assert.equal(MAP().bindings.length, 30);
	assert.equal(MAP().hints.length, 27);
	assert.deepEqual(MAP().leds, []);
	assert.equal(mapModule.BEHRINGER_BCD2000_HARDWARE_CONFIRMED, false);
});

test('play, cue, sync, jog, pitch and volume fader bind chapter 6 wires per deck', () => {
	const wires = {
		1: { play: 19, cue: 18, sync: 16, jog: 19, pitch: 11, fader: 0 },
		2: { play: 27, cue: 26, sync: 24, jog: 18, pitch: 12, fader: 2 }
	};
	for (const deck of DECKS) {
		const w = wires[deck];
		const play = theBinding((b) => b.action.type === 'deck_play_toggle' && b.action.deck === deck);
		assert.deepEqual(play.source, { ch: 1, kind: 'note', id: w.play });
		const cue = theBinding((b) => b.action.type === 'deck_cue' && b.action.deck === deck);
		assert.deepEqual(cue.source, { ch: 1, kind: 'note', id: w.cue });
		const sync = theBinding((b) => b.action.type === 'deck_sync_toggle' && b.action.deck === deck);
		assert.deepEqual(sync.source, { ch: 1, kind: 'note', id: w.sync });
		const jog = theBinding((b) => b.action.type === 'deck_jog' && b.action.deck === deck);
		assert.deepEqual(jog.source, { ch: 1, kind: 'cc', id: w.jog });
		assert.equal(jog.relative, true);
		const pitch = theBinding((b) => b.action.type === 'deck_pitch' && b.action.deck === deck);
		assert.deepEqual(pitch.source, { ch: 1, kind: 'cc', id: w.pitch });
		assert.equal(pitch.action.lsbOffset, null);
		const fader = theBinding(
			(b) =>
				b.action.type === 'mixer_channel' && b.action.deck === deck && b.action.target === 'fader'
		);
		assert.deepEqual(fader.source, { ch: 1, kind: 'cc', id: w.fader });
	}
	const xfader = theBinding(
		(b) => b.action.type === 'mixer_global' && b.action.target === 'crossfader'
	);
	assert.deepEqual(xfader.source, { ch: 1, kind: 'cc', id: 1 });
});

test('EQ and gain bind Table 6.1 CCs per deck', () => {
	const wires = {
		1: { low: 3, mid: 4, high: 5, trim: 6 },
		2: { low: 7, mid: 8, high: 9, trim: 10 }
	};
	for (const deck of DECKS) {
		for (const band of ['low', 'mid', 'high']) {
			const b = theBinding(
				(x) =>
					x.action.type === 'mixer_channel' &&
					x.action.deck === deck &&
					x.action.target === 'eq' &&
					x.action.band === band
			);
			assert.deepEqual(b.source, { ch: 1, kind: 'cc', id: wires[deck][band] });
		}
		const trim = theBinding(
			(b) =>
				b.action.type === 'mixer_channel' && b.action.deck === deck && b.action.target === 'trim'
		);
		assert.deepEqual(trim.source, { ch: 1, kind: 'cc', id: wires[deck].trim });
	}
});

test('FX CONTROL values and buttons are hints, never bindings', () => {
	const fxWires = [
		'1:cc:13',
		'1:cc:14',
		'1:cc:15',
		'1:cc:16',
		...[31, 32, 33, 34].map((n) => `1:note:${n}`)
	];
	const hinted = new Set(MAP().hints.map((h) => sourceKey(h.source)));
	const bound = new Set(MAP().bindings.map((b) => sourceKey(b.source)));
	for (const w of fxWires) {
		assert.ok(hinted.has(w), `FX wire ${w} not hinted`);
		assert.ok(!bound.has(w), `FX wire ${w} bound`);
	}
	assert.deepEqual(
		MAP().bindings.filter((b) => /fx/i.test(b.action.type)),
		[]
	);
});

test('nameMatch resolves BCD2000 only and the registry returns this map', () => {
	const re = new RegExp(MAP().nameMatch, 'i');
	assert.ok(re.test('BCD2000'));
	assert.ok(re.test('BEHRINGER BCD2000 MIDI 1'));
	assert.ok(!re.test('BCD3000'));
	assert.ok(!re.test('BCD20001'));
	assert.ok(!re.test('CMD Studio 4a'));
	assert.ok(!re.test('CMD MM-1'));

	webmidi._resetMidiForTests();
	registry._resetMapsRegistryForTests();
	registry.registerAllDeviceMaps();
	assert.equal(webmidi.resolveMapForPort('BCD2000'), MAP());
	webmidi._resetMidiForTests();
	registry._resetMapsRegistryForTests();
});

test('DEVICE_MAP_ENTRIES is one live key', () => {
	assert.equal(mapModule.DEVICE_MAP_ENTRIES.length, 1);
	assert.equal(mapModule.DEVICE_MAP_ENTRIES[0].key, 'BEHRINGER_BCD2000_MAP');
	assert.equal(mapModule.DEVICE_MAP_ENTRIES[0].live, true);
});

test('map registers cleanly through the core fail-fast validator', () => {
	webmidi._resetMidiForTests();
	webmidi.registerDeviceMap(MAP());
	webmidi._resetMidiForTests();
});
