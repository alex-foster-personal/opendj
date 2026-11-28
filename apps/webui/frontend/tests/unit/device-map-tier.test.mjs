// #15311: which tier a MIDI port's map came from, and whether an installed map
// shadows a builtin one (src/lib/rb/midi/device-map-tier.ts, published on
// MidiDeviceInfo by webmidi.svelte.ts).
//
// Regression lines:
//   if an installed map that also matches a builtin does not report shadowsBuiltin then broken
//   if a builtin-only or installed-only match reports shadowsBuiltin then broken
//   if a port no map matches gets a tier then broken
//   if MidiDeviceInfo does not carry mapTier and shadowsBuiltin from the resolved map then broken

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));

let vite;
let tier; // device-map-tier.ts
let webmidi; // webmidi.svelte.ts
let flx4; // maps/ddj-flx4.ts
let ddj400; // maps/ddj-400.ts
let installed; // installed-maps.ts

const _CITE = { tier: 'hand', cite: 'device-map-tier fixture', verified: false };
const INSTALLED_FLX4 = {
	schemaVersion: 1,
	id: 'opendj-installed-flx4',
	vendor: 'OpenDJ Installed',
	model: 'FLX4 remap',
	nameMatch: 'DDJ-FLX4',
	bindings: [
		{
			source: { ch: 1, kind: 'note', id: 0x20 },
			action: { type: 'deck_play_toggle', deck: 1 },
			provenance: _CITE
		}
	],
	leds: [],
	meters: [],
	init: []
};

function _map(vendor, nameMatch) {
	return { vendor, nameMatch, bindings: [], leds: [] };
}

function _input(id, name) {
	return { id, name, manufacturer: 'Test', state: 'connected', onmidimessage: null };
}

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
	tier = await vite.ssrLoadModule('/src/lib/rb/midi/device-map-tier.ts');
	webmidi = await vite.ssrLoadModule('/src/lib/rb/midi/webmidi.svelte.ts');
	flx4 = await vite.ssrLoadModule('/src/lib/rb/midi/maps/ddj-flx4.ts');
	ddj400 = await vite.ssrLoadModule('/src/lib/rb/midi/maps/ddj-400.ts');
	installed = await vite.ssrLoadModule('/src/lib/rb/midi/installed-maps.ts');
});

after(async () => {
	try {
		webmidi?._resetMidiForTests();
	} finally {
		await vite?.close();
	}
});

test('an installed map that a builtin would also match shadows it', () => {
	const builtin = _map('Pioneer DJ', 'DDJ-FLX4');
	const mine = _map('OpenDJ Installed', 'FLX4');
	const got = tier.resolveMapTier(
		[
			{ map: builtin, tier: 'builtin' },
			{ map: mine, tier: 'installed' }
		],
		'DDJ-FLX4 MIDI 1'
	);
	assert.equal(got.map, mine);
	assert.equal(got.mapTier, 'installed');
	assert.equal(got.shadowsBuiltin, true);
	assert.equal(got.shadowedVendor, 'Pioneer DJ');
});

test('a single-tier match shadows nothing, and no match has no tier', () => {
	const entries = [
		{ map: _map('Pioneer DJ', 'DDJ-400'), tier: 'builtin' },
		{ map: _map('OpenDJ Installed', 'Acme Pad'), tier: 'installed' }
	];
	assert.deepEqual(
		{ ...tier.resolveMapTier(entries, 'DDJ-400'), map: null },
		{ map: null, mapTier: 'builtin', shadowsBuiltin: false, shadowedVendor: null }
	);
	const acme = tier.resolveMapTier(entries, 'Acme Pad');
	assert.equal(acme.mapTier, 'installed');
	assert.equal(acme.shadowsBuiltin, false);
	assert.deepEqual(tier.resolveMapTier(entries, 'Unknown Box'), {
		map: null,
		mapTier: null,
		shadowsBuiltin: false,
		shadowedVendor: null
	});
});

test('MidiDeviceInfo carries mapTier and shadowsBuiltin for each connected port', async () => {
	const access = {
		inputs: new Map(
			[
				_input('flx4-in', 'DDJ-FLX4'),
				_input('ddj-in', 'DDJ-400'),
				_input('acme-in', 'Acme Pad')
			].map((input) => [input.id, input])
		),
		outputs: new Map(),
		onstatechange: null
	};
	Object.defineProperty(globalThis, 'navigator', {
		value: { requestMIDIAccess: async () => access },
		configurable: true
	});
	webmidi._resetMidiForTests();
	webmidi.registerDeviceMap(flx4.FLX4_MAP);
	webmidi.registerDeviceMap(ddj400.DDJ400_MAP);
	webmidi.registerDeviceMap(installed.deviceMapFromDoc(INSTALLED_FLX4), 'installed');
	await webmidi.initMidi();
	const byId = new Map(webmidi.midiState.devices.map((d) => [d.id, d]));
	assert.equal(byId.get('flx4-in').mapVendor, 'OpenDJ Installed');
	assert.equal(byId.get('flx4-in').mapTier, 'installed');
	assert.equal(byId.get('flx4-in').shadowsBuiltin, true);
	assert.equal(byId.get('flx4-in').shadowedVendor, flx4.FLX4_MAP.vendor);
	assert.equal(byId.get('ddj-in').mapTier, 'builtin');
	assert.equal(byId.get('ddj-in').shadowsBuiltin, false);
	assert.equal(byId.get('acme-in').mapTier, null);
	assert.equal(byId.get('acme-in').shadowsBuiltin, false);
});
