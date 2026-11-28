// The P32 practice panel must resolve through the shipped map and preserve each named pad layer.

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const PANEL = resolve(
	FRONTEND_ROOT,
	'../../../tools/deck-diagrams/devices/hercules-p32-dj/panel.json'
);

let vite;
let bindings;
let devices;
let layers;
let map;
const layout = JSON.parse(readFileSync(PANEL, 'utf8'));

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
	bindings = await vite.ssrLoadModule('/src/lib/components/rb/practice/practice-bindings.ts');
	devices = await vite.ssrLoadModule('/src/lib/components/rb/practice/practice-devices.ts');
	layers = await vite.ssrLoadModule('/src/lib/components/rb/practice/practice-pad-layers.ts');
	({ HERCULES_P32_DJ_MAP: map } = await vite.ssrLoadModule(
		'/src/lib/rb/midi/maps/hercules-p32-dj.ts'
	));
});

after(async () => {
	await vite.close();
});

const control = (id) => {
	const found = layout.controls.find((row) => row.id === id);
	assert.ok(found, `panel has ${id}`);
	return found;
};

test('the self-registered practice fragment finds the real P32 map', () => {
	assert.equal(devices.practiceMapFor(layout), map);
	assert.equal(layout.controls.length, 86);
	assert.doesNotThrow(() => bindings.resolveLayout(map, layout));
});

test('representative controls resolve to the shipped actions and hints stay inert', () => {
	assert.deepEqual(bindings.resolveControl(map, control('d1-play')).binding.action, {
		type: 'deck_play_toggle',
		deck: 1
	});
	assert.deepEqual(bindings.resolveControl(map, control('d2-cue')).binding.action, {
		type: 'deck_cue',
		deck: 2
	});
	assert.deepEqual(bindings.resolveControl(map, control('d1-load')).binding.action, {
		type: 'browse_load',
		deck: 1
	});
	assert.deepEqual(bindings.resolveControl(map, control('d1-low')).binding.action, {
		type: 'mixer_channel',
		deck: 1,
		target: 'eq',
		band: 'low'
	});
	assert.deepEqual(bindings.resolveControl(map, control('d2-high')).binding.action, {
		type: 'mixer_channel',
		deck: 2,
		target: 'eq',
		band: 'high'
	});
	assert.deepEqual(bindings.resolveControl(map, control('crossfader')).binding.action, {
		type: 'mixer_global',
		target: 'crossfader'
	});
	assert.equal(bindings.resolveControl(map, control('d1-shift')).kind, 'inert');
	assert.equal(bindings.resolveControl(map, control('d1-fx-1')).kind, 'inert');
	assert.equal(bindings.resolveControl(map, control('d1-filter-encoder')).kind, 'inert');
});

test('the real panel has the expected bound physical control count', () => {
	const resolved = bindings.resolveLayout(map, layout);
	assert.equal(resolved.length, 86);
	assert.equal(resolved.filter((row) => row.kind === 'bound').length, 38);
	assert.equal(resolved.filter((row) => row.kind === 'inert').length, 48);
});

test('both decks expose exact pad wires for every named mode', () => {
	const bases = { hot_cue: 0x54, beat_loop: 0x44, slicer: 0x34, sampler: 0x24 };
	for (const deck of [1, 2]) {
		for (const [mode, base] of Object.entries(bases)) {
			for (let pad = 1; pad <= 16; pad += 1) {
				const resolved = bindings.resolveControl(
					map,
					control(`d${deck}-pad-${pad}`),
					false,
					{ [`d${deck}`]: mode },
					layout
				);
				assert.deepEqual(resolved.wire, { ch: deck + 1, kind: 'note', id: base + pad - 1 });
				assert.equal(resolved.control.pad_layers[mode].shift_midi, null);
				assert.equal(
					bindings.resolveControl(
						map,
						control(`d${deck}-pad-${pad}`),
						true,
						{ [`d${deck}`]: mode },
						layout
					).kind,
					'unwired'
				);
				if (mode === 'hot_cue' && pad <= 8) assert.equal(resolved.kind, 'bound');
				else assert.equal(resolved.kind, 'inert');
			}
		}
	}
});

test('hinted pads and SHIFT stay inert and never dispatch an action', () => {
	const calls = [];
	const sinks = {
		action(action) {
			calls.push(action);
		},
		shift() {
			assert.fail('inert controls must not update SHIFT state');
		}
	};
	for (const resolved of [
		bindings.resolveControl(map, control('d1-shift')),
		bindings.resolveControl(map, control('d1-pad-9')),
		bindings.resolveControl(map, control('d1-pad-1'), false, { d1: 'slicer' }, layout)
	]) {
		assert.equal(bindings.dispatchPractice(resolved, { pressed: true }, sinks), 'inert');
	}
	assert.deepEqual(calls, []);
});

test('pad selection is independent, serializable and validates commands', () => {
	let selection = layers.initialPadLayers(layout);
	selection = layers.selectPadLayer(layout, selection, {
		type: 'select',
		group: 'd1',
		mode: 'slicer'
	});
	assert.deepEqual(selection, { d1: 'slicer', d2: 'hot_cue' });
	assert.throws(() =>
		layers.selectPadLayer(layout, selection, { type: 'select', group: 'd1', mode: 'missing' })
	);
	const query = layers.queryPadLayers(layout, map, selection, false);
	assert.deepEqual(JSON.parse(JSON.stringify(query)), query);
	assert.equal(query.pads.find((pad) => pad.id === 'd1-pad-1').wire.id, 0x34);
	assert.equal(query.pads.find((pad) => pad.id === 'd2-pad-1').wire.id, 0x54);
	selection = layers.selectPadLayer(layout, selection, {
		type: 'select',
		group: 'd1',
		mode: 'hot_cue'
	});
	assert.deepEqual(selection, { d1: 'hot_cue', d2: 'hot_cue' });
	assert.deepEqual(
		JSON.parse(JSON.stringify(layers.queryPadLayers(layout, map, selection, false))),
		layers.queryPadLayers(layout, map, selection, false)
	);
});

test('held bound pad releases its original action after switching to an inert layer', () => {
	const pad = control('d1-pad-1');
	const calls = [];
	const holds = bindings.createPracticeHolds({
		action(action, value) {
			calls.push({ action, value });
		},
		shift() {
			assert.fail('pad hold should not update SHIFT');
		}
	});
	const hotCue = bindings.resolveControl(map, pad, false, { d1: 'hot_cue' }, layout);
	holds.press(hotCue);
	const inert = bindings.resolveControl(map, pad, false, { d1: 'sampler' }, layout);
	assert.equal(inert.kind, 'inert');
	holds.release(pad.id);
	assert.equal(calls.length, 2);
	assert.deepEqual(
		calls.map((row) => row.action),
		[hotCue.binding.action, hotCue.binding.action]
	);
	assert.deepEqual(
		calls.map((row) => row.value.pressed),
		[true, false]
	);
});
