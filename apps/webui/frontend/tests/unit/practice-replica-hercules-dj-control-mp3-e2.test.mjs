// [if] the MP3 e2 practice map resolves the traced layers [then] broken, [else stop].

import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const PANEL = resolve(
	FRONTEND_ROOT,
	'../../../tools/deck-diagrams/devices/hercules-dj-control-mp3-e2/panel.json'
);
const layout = JSON.parse(readFileSync(PANEL, 'utf8'));

let vite;
let bindings;
let devices;
let layers;
let map;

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
	({ HERCULES_MP3_E2_MAP: map } = await vite.ssrLoadModule(
		'/src/lib/rb/midi/maps/hercules-dj-control-mp3-e2.ts'
	));
});

after(async () => {
	await vite.close();
});

const control = (id) => {
	const row = layout.controls.find((candidate) => candidate.id === id);
	assert.ok(row, `panel has ${id}`);
	return row;
};

test('the globbed practice registry serves the Hercules map', () => {
	assert.equal(devices.practiceMapFor(layout), map);
	assert.equal(bindings.resolveLayout(map, layout).length, 49);
});

test('transport, mixer and browser wires resolve through the real map', () => {
	assert.deepEqual(bindings.resolveControl(map, control('d1-play')).binding.action, {
		type: 'deck_play_toggle',
		deck: 1
	});
	assert.deepEqual(bindings.resolveControl(map, control('d2-cue')).binding.action, {
		type: 'deck_cue',
		deck: 2
	});
	assert.deepEqual(bindings.resolveControl(map, control('d1-volume')).binding.action, {
		type: 'mixer_channel',
		deck: 1,
		target: 'fader'
	});
	assert.deepEqual(bindings.resolveControl(map, control('crossfader')).binding.action, {
		type: 'mixer_global',
		target: 'crossfader'
	});
	assert.equal(bindings.resolveControl(map, control('scratch')).kind, 'inert');
});

test('every mapped action and hint has a traced control on both decks', () => {
	const controlsByWire = new Map();
	for (const row of layout.controls) {
		for (const wire of [row.midi, row.shift_midi]) {
			if (wire !== null) controlsByWire.set(`${wire.ch}:${wire.kind}:${wire.id}`, row.id);
		}
	}
	for (const row of [...map.bindings, ...map.hints]) {
		const wire = row.source;
		const key = `${wire.ch}:${wire.kind}:${wire.id}`;
		if (!controlsByWire.has(key))
			assert.ok(new Set(['1:note:20', '1:note:40']).has(key), `map wire ${wire.id} is not traced`);
	}
	for (const row of layout.controls) {
		const resolved = bindings.resolveControl(map, row);
		assert.ok(['bound', 'inert'].includes(resolved.kind), `${row.id} did not resolve`);
		if (resolved.kind === 'bound')
			assert.equal(
				resolved.binding.action.deck ?? null,
				row.id.startsWith('d2-') ? 2 : row.id.startsWith('d1-') ? 1 : null
			);
	}
	for (const deck of [1, 2]) {
		for (const action of [
			'deck_play_toggle',
			'deck_cue',
			'deck_sync_toggle',
			'channel_cue',
			'browse_load',
			'deck_tempo_nudge',
			'deck_jog',
			'mixer_channel',
			'deck_beat_loop'
		]) {
			assert.ok(
				map.bindings.some(
					(row) =>
						row.action.type === action &&
						(row.action.deck === undefined || row.action.deck === deck)
				),
				`missing deck ${deck} action ${action}`
			);
		}
	}
});

test('each deck selects all loop and effects pad wires independently', () => {
	let selection = layers.initialPadLayers(layout);
	assert.deepEqual(selection, { d1: 'loops', d2: 'loops' });
	for (const deck of [1, 2]) {
		for (const pad of [1, 2, 3, 4]) {
			const loop = bindings.resolveControl(
				map,
				control(`d${deck}-pad-${pad}`),
				false,
				selection,
				layout
			);
			assert.equal(loop.kind, 'bound');
			assert.deepEqual(loop.binding.action, {
				type: 'deck_beat_loop',
				deck,
				beats: 4 * 2 ** (pad - 1)
			});
			assert.deepEqual(loop.wire, { ch: 1, kind: 'note', id: (deck === 1 ? 0 : 20) + pad });
		}
	}
	selection = layers.selectPadLayer(layout, selection, {
		type: 'select',
		group: 'd1',
		mode: 'effects'
	});
	for (const pad of [1, 2, 3, 4]) {
		const d1Effects = bindings.resolveControl(
			map,
			control(`d1-pad-${pad}`),
			false,
			selection,
			layout
		);
		assert.equal(d1Effects.kind, 'inert');
		assert.deepEqual(d1Effects.wire, { ch: 1, kind: 'note', id: 4 + pad });
		const d2Loops = bindings.resolveControl(
			map,
			control(`d2-pad-${pad}`),
			false,
			selection,
			layout
		);
		assert.equal(d2Loops.kind, 'bound');
		assert.deepEqual(d2Loops.wire, { ch: 1, kind: 'note', id: 20 + pad });
	}
	selection = layers.selectPadLayer(layout, selection, {
		type: 'select',
		group: 'd2',
		mode: 'effects'
	});
	for (const deck of [1, 2]) {
		for (const pad of [1, 2, 3, 4]) {
			const effects = bindings.resolveControl(
				map,
				control(`d${deck}-pad-${pad}`),
				false,
				selection,
				layout
			);
			assert.equal(effects.kind, 'inert');
			assert.deepEqual(effects.wire, { ch: 1, kind: 'note', id: (deck === 1 ? 4 : 24) + pad });
		}
	}
	assert.equal(
		bindings.resolveControl(map, control('d1-pad-1'), true, selection, layout).kind,
		'unwired'
	);
	assert.equal(
		bindings.resolveControl(map, control('d2-pad-1'), true, selection, layout).kind,
		'unwired'
	);
});

test('null SHIFT rows preserve hints and inert dispatch', () => {
	const sinks = {
		action: () => assert.fail('inert control dispatched an action'),
		shift: () => assert.fail('hint changed SHIFT state')
	};
	for (const row of layout.controls.filter(
		(candidate) => candidate.shift_midi === null && candidate.pad_layers === undefined
	)) {
		const base = bindings.resolveControl(map, row, false);
		const shifted = bindings.resolveControl(map, row, true);
		assert.deepEqual(shifted.wire, base.wire, row.id);
		if (base.kind === 'inert')
			assert.equal(bindings.dispatchPractice(shifted, { pressed: true }, sinks), 'inert', row.id);
	}
	const hint = bindings.resolveControl(map, control('d1-master-tempo'));
	assert.equal(hint.kind, 'inert');
	assert.match(bindings.controlTitle(hint), /PARITY-TODO/);
});
