// [if] 600 messages go through the real learn-log path [then] learnLog keeps 500 and the oldest 100 are gone, [else stop]
// [if] MidiLearnLogRows.svelte is read [then] it slices to LEARN_LOG_VIEW_ROWS unless Show all is on and filters on deviceName === device, [else stop]
//
// The cap runs through initMidi() -> _dispatch with a fake MIDIAccess, as
// midi-dispatch.test.mjs does; nothing in src/ is stubbed.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { svelte } from '@sveltejs/vite-plugin-svelte';
import { createServer } from 'vite';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const ROWS_SOURCE = resolve(FRONTEND_ROOT, 'src/lib/components/rb/midi/MidiLearnLogRows.svelte');

let vite;
let webmidi;

const boxIn = {
	id: 'box-in',
	name: 'Unmapped Box',
	manufacturer: 'Nobody',
	state: 'connected',
	onmidimessage: null
};
const fakeAccess = {
	inputs: new Map([[boxIn.id, boxIn]]),
	outputs: new Map(),
	onstatechange: null
};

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
	await webmidi.initMidi();
});

after(async () => {
	try {
		webmidi?._resetMidiForTests();
	} finally {
		await vite?.close();
	}
});

test('600 messages leave the newest 500 in the learn log', () => {
	assert.equal(webmidi.LEARN_LOG_CAP, 500);
	webmidi.learnLog.length = 0;
	// Message i carries i as (data1, data2) = (i % 128, i >> 7), so each is identifiable.
	for (let i = 0; i < 600; i += 1)
		boxIn.onmidimessage({ data: Uint8Array.of(0xb0, i % 128, i >> 7) });
	const ids = webmidi.learnLog.map((entry) => entry.data1 + entry.data2 * 128);
	assert.equal(ids.length, 500);
	assert.equal(ids[0], 599, 'newest first');
	assert.equal(ids[ids.length - 1], 100, 'the oldest kept is message 100');
	assert.equal(
		ids.some((id) => id < 100),
		false,
		'the oldest 100 are gone'
	);
});

test('the rows view slices to LEARN_LOG_VIEW_ROWS unless Show all, and filters by device', () => {
	assert.equal(webmidi.LEARN_LOG_VIEW_ROWS, 50);
	const source = readFileSync(ROWS_SOURCE, 'utf8')
		.replace(/<!--[\s\S]*?-->/g, '')
		.replace(/\/\*[\s\S]*?\*\//g, '')
		.replace(/^\s*\/\/.*$/gm, '');
	assert.match(source, /showAll\s*\?\s*matching\s*:\s*matching\.slice\(0,\s*LEARN_LOG_VIEW_ROWS\)/);
	assert.match(source, /entry\.deviceName\s*===\s*device/);
	assert.match(source, /\{#each shown as entry\}/);
	assert.match(source, /Show all \(\$\{matching\.length\}\)/);
});
