/**
 * requirement: FXROLL-16911
 *
 * [if] a Beat Loop / Roll pad is held [then] roll stays active until release, [else stop].
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

const read = (path) =>
	readFileSync(fileURLToPath(new URL(`../../src/lib/${path}`, import.meta.url)), 'utf8');
const deckSvelte = read('components/rb/Deck.svelte');
const padsSvelte = read('components/rb/deck/BeatLoopPads.svelte');

let pads;
let catalog;
let ipc;
let vite;

test.before(async () => {
	const { createServer } = await import('vite');
	const { svelte } = await import('@sveltejs/vite-plugin-svelte');
	const { resolve } = await import('node:path');
	const frontendRoot = fileURLToPath(new URL('../..', import.meta.url));
	vite = await createServer({
		root: frontendRoot,
		configFile: false,
		appType: 'custom',
		logLevel: 'silent',
		server: { middlewareMode: true, watch: null },
		plugins: [svelte()],
		resolve: { alias: { $lib: resolve(frontendRoot, 'src/lib') }, conditions: ['browser'] }
	});
	pads = await vite.ssrLoadModule('/src/lib/rb/beat-loop-roll-pads.ts');
	catalog = await vite.ssrLoadModule('/src/lib/rb/pad-mode-catalog.ts');
	ipc = await vite.ssrLoadModule('/src/lib/rb/performance-ipc.svelte.ts');
});

test.after(async () => {
	await vite?.close();
});

test('A-H use the Mixtour bounce bank and fractional labels', () => {
	assert.deepEqual(
		pads.BEAT_LOOP_ROLL_PADS.map((pad) => [pad.slot, pad.beats]),
		[
			['A', 0.03125],
			['B', 0.0625],
			['C', 0.125],
			['D', 0.25],
			['E', 0.5],
			['F', 1],
			['G', 2],
			['H', 4]
		]
	);
	assert.deepEqual(
		pads.BEAT_LOOP_ROLL_PADS.map((pad) => pads.beatLoopRollPadLabel(pad.beats)),
		['1/32', '1/16', '1/8', '1/4', '1/2', '1', '2', '4']
	);
});

test('nested pad 6 then 3 releases in roll-stack order with captured generations', () => {
	const controller = new pads.BeatLoopRollPadController();
	const six = { source: 'mixtour', pad: 6, identity: 'midi' };
	const three = { source: 'mixtour', pad: 3, identity: 'midi' };
	const sixPress = controller.press(1, six, 1, 41);
	const threePress = controller.press(1, three, 0.125, 41);
	assert.deepEqual(
		[sixPress.transition.command, threePress.transition.command],
		[
			{ type: 'roll', deck: 1, beats: 1 },
			{ type: 'roll', deck: 1, beats: 0.125 }
		]
	);
	assert.deepEqual(
		controller.release(1, three).map((item) => item.command),
		[{ type: 'roll', deck: 1, beats: null }]
	);
	assert.deepEqual(
		controller.release(1, six).map((item) => item.command),
		[{ type: 'roll', deck: 1, beats: null }]
	);
	assert.equal(controller.release(1, three).length, 0);
});

test('an older release is drained only after the newer hold releases', () => {
	const controller = new pads.BeatLoopRollPadController();
	const old = { source: 'screen', pad: 6, identity: 'pointer:1' };
	const newer = { source: 'screen', pad: 3, identity: 'pointer:2' };
	controller.press(2, old, 1, 9);
	controller.press(2, newer, 0.125, 10);
	assert.deepEqual(controller.release(2, old), []);
	assert.deepEqual(
		controller.release(2, newer).map((item) => item.if_load_generation),
		[10, 9]
	);
});

test('duplicate and unmatched transitions do not corrupt independent decks or sources', () => {
	const controller = new pads.BeatLoopRollPadController();
	const otherDeck = new pads.BeatLoopRollPadController();
	const key = { source: 'device-a', pad: 1, identity: 'midi' };
	assert.equal(controller.press(1, key, 0.03125, 1).accepted, true);
	assert.equal(controller.press(1, key, 0.03125, 1).transition, null);
	assert.deepEqual(controller.release(1, { ...key, source: 'device-b' }), []);
	assert.equal(otherDeck.press(2, key, 0.0625, 2).accepted, true);
	assert.equal(controller.depth, 1);
	controller.reject(key);
	assert.equal(controller.depth, 0);
	assert.deepEqual(
		otherDeck.release(2, key).map((item) => item.command.beats),
		[null]
	);
});

test('the engine stack depth is capped and a failed engage leaves no phantom hold', () => {
	const controller = new pads.BeatLoopRollPadController();
	for (let pad = 1; pad <= 8; pad += 1) {
		assert.equal(
			controller.press(1, { source: 'x', pad, identity: 'midi' }, 1, pad).accepted,
			true
		);
	}
	assert.equal(
		controller.press(1, { source: 'x', pad: 1, identity: 'other' }, 1, 9).accepted,
		false
	);
	controller.reject({ source: 'x', pad: 8, identity: 'midi' });
	assert.equal(controller.depth, 7);
	assert.equal(
		controller.press(1, { source: 'x', pad: 1, identity: 'other' }, 1, 9).accepted,
		true
	);
});

test('a failed newer engage drains an older hold already released by the user', () => {
	const controller = new pads.BeatLoopRollPadController();
	const old = { source: 'x', pad: 6, identity: 'midi' };
	const newer = { source: 'x', pad: 3, identity: 'midi' };
	controller.press(1, old, 1, 1);
	controller.press(1, newer, 0.125, 1);
	assert.deepEqual(controller.release(1, old), []);
	assert.deepEqual(
		controller.reject(newer).map((item) => item.command),
		[{ type: 'roll', deck: 1, beats: null }]
	);
});

test('a late failure cannot reject a replacement hold with the same identity', () => {
	const controller = new pads.BeatLoopRollPadController();
	const key = { source: 'x', pad: 3, identity: 'pointer:1' };
	const first = controller.press(1, key, 0.125, 1).transition;
	controller.release(1, key);
	const replacement = controller.press(1, key, 0.125, 1).transition;
	if (first === null || replacement === null) throw new Error('test press was not accepted');
	assert.deepEqual(controller.reject(first), []);
	assert.equal(controller.depth, 1);
});

test('the real performance parser accepts the unchanged roll wire payload', () => {
	assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'roll', deck: 1, beats: 0.125 }), {
		type: 'roll',
		deck: 1,
		beats: 0.125
	});
	assert.deepEqual(ipc.parsePerformanceCommandForTest({ type: 'roll', deck: 1, beats: null }), {
		type: 'roll',
		deck: 1,
		beats: null
	});
});

test('the mounted beat-loop mode is the shared momentary bank', () => {
	assert.match(deckSvelte, /padModeFor\(deckId\) === 'beat-loop'\}\s*<BeatLoopPads\s+\{deck\}/);
	assert.match(deckSvelte, /pressBeatLoopRoll\(deckId/);
	assert.match(deckSvelte, /releaseBeatLoopRoll\(deckId/);
	assert.match(deckSvelte, /releaseBeatLoopRollSource\(deckId/);
	assert.match(padsSvelte, /onpointerdown/);
	assert.match(padsSvelte, /onpointerup/);
	assert.match(padsSvelte, /onpointercancel/);
	assert.match(padsSvelte, /onpointerleave/);
	assert.match(padsSvelte, /onlostpointercapture/);
	assert.match(padsSvelte, /onkeyup/);
	assert.match(padsSvelte, /onblur/);
	assert.match(padsSvelte, /rollBeats === pad\.beats/);
	assert.match(padsSvelte, /processor_error/);
	assert.doesNotMatch(padsSvelte, /performance-ipc|beat-loop-roll-runtime/);
	assert.doesNotMatch(padsSvelte, /onclick/);
});

test('the catalog marks beat-loop built with its final menu label', () => {
	const entry = catalog.PAD_MODE_CATALOG.find((candidate) => candidate.id === 'beat-loop');
	assert.equal(entry.built, true);
	assert.equal(catalog.padModeMenuLabel(entry), 'Beat Loop / Roll');
});
