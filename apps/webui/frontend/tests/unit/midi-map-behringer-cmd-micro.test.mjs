// requirement: MIDI-16855
// Unit tests for the Behringer CMD Micro device map
// (src/lib/rb/midi/maps/behringer-cmd-micro.ts).
//
// Regression lines:
//   if registerDeviceMap(BEHRINGER_CMD_MICRO_MAP) throws then broken
//   if nameMatch claims CMD Studio 4a, MM-1 or other CMD units then broken
//   if any bound or hinted (ch, kind, id) is absent from the [CHART] allow-list then broken
//   if play, cue, sync, faders, crossfader or jogs are unbound then broken
//   if a wire is both bound and hinted then broken

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));

let vite;
let webmidi;
let mod;
let map;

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
	mod = await vite.ssrLoadModule('/src/lib/rb/midi/maps/behringer-cmd-micro.ts');
	map = mod.BEHRINGER_CMD_MICRO_MAP;
});

after(async () => {
	await vite.close();
});

// ------------------------------------------------- [CHART] allow-list

const key = (s) => `${s.ch}:${s.kind}:${s.id}`;

/** Every INPUT wire printed on the Behringer CMD MICRO MIDI MAP (all ch 1). */
const _NOTES = [
	1, 2, 16, 17, 18, 19, 20, 22, 23, 24, 25, 32, 33, 34, 36, 37, 38, 39, 40, 41, 48, 49
];
const _CC = [16, 17, 18, 32, 33, 34, 48, 49, 50, 64];
const CHART_INPUT = new Set([
	..._NOTES.map((id) => key({ ch: 1, kind: 'note', id })),
	..._CC.map((id) => key({ ch: 1, kind: 'cc', id }))
]);
/** Red (LED feedback) controls on the chart: play, cue, CUE A/B per deck. */
const CHART_OUTPUT = new Set(
	[23, 24, 25, 39, 40, 41].map((id) => key({ ch: 1, kind: 'note', id }))
);

const find = (pred) => map.bindings.filter(pred);
const at = (kind, id) => (b) => b.source.ch === 1 && b.source.kind === kind && b.source.id === id;

// --------------------------------------------------------------- tests

test('map registers cleanly through the core fail-fast validator', () => {
	webmidi._resetMidiForTests();
	webmidi.registerDeviceMap(map);
	webmidi._resetMidiForTests();
});

test('nameMatch claims the CMD Micro only', () => {
	const re = new RegExp(map.nameMatch, 'i');
	for (const name of [
		'CMD Micro',
		'CMD MICRO',
		'CMDMicro',
		'CMD Micro MIDI 1',
		'Behringer CMD Micro'
	])
		assert.ok(re.test(name), name);
	for (const name of ['CMD Studio 4a', 'CMD MM-1', 'CMD PL-1', 'CMD DC-1', 'CMD Microphone'])
		assert.ok(!re.test(name), name);
});

test('every binding, hint and LED wire is in the chart', () => {
	for (const b of map.bindings)
		assert.ok(CHART_INPUT.has(key(b.source)), `binding ${key(b.source)}`);
	for (const h of map.hints) assert.ok(CHART_INPUT.has(key(h.source)), `hint ${key(h.source)}`);
	for (const l of map.leds)
		assert.ok(
			CHART_OUTPUT.has(key({ ch: l.out.ch, kind: 'note', id: l.out.note })),
			`led note ${l.out.note}`
		);
});

test('every chart input wire is bound or hinted', () => {
	const covered = new Set([...map.bindings, ...map.hints].map((x) => key(x.source)));
	for (const k of CHART_INPUT) assert.ok(covered.has(k), k);
});

test('play, cue, sync, load, pfl, fader, pitch and jog are bound per deck', () => {
	for (const [deck, play, cue, sync, load, pfl, faderCc, pitchCc, jogCc] of [
		[1, 23, 24, 22, 20, 25, 18, 16, 17],
		[2, 39, 40, 38, 37, 41, 34, 32, 33]
	]) {
		for (const [id, type] of [
			[play, 'deck_play_toggle'],
			[cue, 'deck_cue'],
			[sync, 'deck_sync_toggle'],
			[load, 'browse_load'],
			[pfl, 'channel_cue']
		]) {
			const hits = find((b) => b.action.type === type && b.action.deck === deck);
			assert.equal(hits.length, 1, `${type} deck ${deck}`);
			assert.ok(at('note', id)(hits[0]), `${type} deck ${deck}`);
		}
		const fader = find(
			(b) =>
				b.action.type === 'mixer_channel' && b.action.deck === deck && b.action.target === 'fader'
		);
		assert.equal(fader.length, 1);
		assert.ok(at('cc', faderCc)(fader[0]));
		const pitch = find((b) => b.action.type === 'deck_pitch' && b.action.deck === deck);
		assert.equal(pitch.length, 1);
		assert.ok(at('cc', pitchCc)(pitch[0]));
		assert.equal(pitch[0].action.lsbOffset, null);
		const jogs = find((b) => b.action.type === 'deck_jog' && b.action.deck === deck);
		assert.equal(jogs.length, 1);
		assert.ok(at('cc', jogCc)(jogs[0]) && jogs[0].relative && jogs[0].relativeCentered);
	}
});

test('hot cues 1 and 2 are slots A and B', () => {
	for (const [deck, ids] of [
		[1, [18, 19]],
		[2, [34, 36]]
	]) {
		ids.forEach((id, i) => {
			const b = find(at('note', id));
			assert.equal(b.length, 1);
			assert.deepEqual(b[0].action, { type: 'deck_hot_cue', deck, slot: ['A', 'B'][i] });
		});
	}
});

test('global browse, main level, cue level and crossfader', () => {
	const browse = find(at('cc', 50))[0];
	assert.equal(browse.action.type, 'browse_encoder');
	assert.ok(browse.relative && browse.relativeCentered && browse.relativeUnit);
	assert.equal(find(at('cc', 48))[0].action.target, 'master');
	assert.equal(find(at('cc', 49))[0].action.type, 'headphone_level');
	assert.equal(find(at('cc', 64))[0].action.target, 'crossfader');
});

test('pitch bend, jog touch and LEFT/RIGHT are hints, not bindings', () => {
	for (const id of [16, 17, 32, 33, 1, 2, 48, 49]) {
		assert.equal(find(at('note', id)).length, 0, `note ${id}`);
		assert.ok(map.hints.some((h) => key(h.source) === key({ ch: 1, kind: 'note', id })));
	}
	assert.equal(map.hints.length, 8);
});

test('no shift bindings; binding count 24; LEDs on play and PFL', () => {
	assert.ok(map.bindings.every((b) => !b.shift));
	assert.equal(map.bindings.length, 24);
	assert.deepEqual(
		map.leds.map((l) => l.out.note),
		[23, 25, 39, 41]
	);
});

test('self-registers live and is flagged hardware-unconfirmed', () => {
	assert.equal(mod.DEVICE_MAP_ENTRIES.length, 1);
	assert.equal(mod.DEVICE_MAP_ENTRIES[0].key, 'BEHRINGER_CMD_MICRO_MAP');
	assert.equal(mod.DEVICE_MAP_ENTRIES[0].live, true);
	assert.equal(mod.BEHRINGER_CMD_MICRO_HARDWARE_CONFIRMED, false);
});

test('no wire is duplicated across bindings and hints', () => {
	const keys = [...map.bindings, ...map.hints].map((x) => key(x.source));
	assert.equal(new Set(keys).size, keys.length);
});
