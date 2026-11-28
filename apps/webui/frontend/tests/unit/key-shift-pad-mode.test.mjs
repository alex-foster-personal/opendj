/**
 * requirement: DECKUX-15649b
 *
 * Key Shift pad mode (issue #9758): [if] the pads are not -3, -2, -1, reset, +1, +2, +3, +4, a press sends anything but `key_shift` with that value, the lit pad does not follow the deck's key shift, or the catalog still marks key-shift unbuilt [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { createServer } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { resolve } from 'node:path';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const read = (path) =>
	readFileSync(fileURLToPath(new URL(`../../src/lib/${path}`, import.meta.url)), 'utf8');
const deckSvelte = read('components/rb/Deck.svelte');
const padsSvelte = read('components/rb/deck/KeyShiftPads.svelte');

let vite;
let pads;
let catalog;
let state;
let ipc;

test.before(async () => {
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
	pads = await vite.ssrLoadModule('/src/lib/rb/key-shift-pads.ts');
	catalog = await vite.ssrLoadModule('/src/lib/rb/pad-mode-catalog.ts');
	state = await vite.ssrLoadModule('/src/lib/rb/pad-mode-state.svelte.ts');
	ipc = await vite.ssrLoadModule('/src/lib/rb/performance-ipc.svelte.ts');
});

test.after(async () => {
	await vite.close();
});

test('A-H are -3, -2, -1, reset, +1, +2, +3, +4 semitones', () => {
	assert.deepEqual(
		pads.KEY_SHIFT_PADS.map((pad) => [pad.slot, pad.semitones]),
		[
			['A', -3],
			['B', -2],
			['C', -1],
			['D', 0],
			['E', 1],
			['F', 2],
			['G', 3],
			['H', 4]
		]
	);
	assert.deepEqual(
		pads.KEY_SHIFT_PADS.map((pad) => pads.keyShiftPadLabel(pad.semitones)),
		['-3', '-2', '-1', 'RESET', '+1', '+2', '+3', '+4']
	);
});

test('each pad sends key_shift with its value and the reset pad sends 0', () => {
	for (const pad of pads.KEY_SHIFT_PADS) {
		assert.deepEqual(pads.keyShiftPadCommand(2, pad.semitones), {
			type: 'key_shift',
			deck: 2,
			semitones: pad.semitones
		});
	}
	assert.equal(pads.keyShiftPadCommand(1, 0).semitones, 0);
	assert.throws(() => pads.keyShiftPadCommand(1, 5), /-3 to \+4/);
});

test('the lit pad follows the deck key shift, wherever it was set', () => {
	const litFor = (current) =>
		pads.KEY_SHIFT_PADS.filter((pad) => pads.keyShiftPadLit(current, pad.semitones)).map(
			(p) => p.slot
		);
	assert.deepEqual(litFor(0), ['D']);
	assert.deepEqual(litFor(-2), ['B']);
	assert.deepEqual(litFor(4), ['H']);
	assert.deepEqual(litFor(7), []);
	assert.match(padsSvelte, /keyShiftPadLit\(deck\.key_shift_semitones, pad\.semitones\)/);
});

test('the component sends the pad command and Deck.svelte shows it only in Key Shift mode', () => {
	assert.match(padsSvelte, /onPress\(keyShiftPadCommand\(deck\.deck_id, pad\.semitones\)\)/);
	assert.match(
		deckSvelte,
		/padModeFor\(deckId\) === 'key-shift'\}\s*<KeyShiftPads \{deck\} \{pending\} onPress=\{runPerformanceCommandFromUi\} \/>/
	);
});

test('agent parity: the typed dispatcher accepts every pad command as is', () => {
	for (const pad of pads.KEY_SHIFT_PADS) {
		const command = pads.keyShiftPadCommand(4, pad.semitones);
		assert.deepEqual(ipc.parsePerformanceCommandForTest(command), command);
	}
});

test('the catalog marks key-shift built and the mode is per deck', () => {
	const entry = catalog.PAD_MODE_CATALOG.find((candidate) => candidate.id === 'key-shift');
	assert.equal(entry.built, true);
	assert.equal(catalog.padModeMenuLabel(entry), 'Key Shift');
	state.setPadMode(2, 'key-shift');
	assert.equal(state.padModeFor(2), 'key-shift');
	assert.equal(state.padModeFor(1), 'hot-cue');
	state.setPadMode(2, 'hot-cue');
});
