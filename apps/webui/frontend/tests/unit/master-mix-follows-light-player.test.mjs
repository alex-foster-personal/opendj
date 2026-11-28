// requirement: SET-12
// requirement: FT-16586
// [if] a set recording runs and the light player plays the track Gig handed to Library [then] the master tap records the light player's bus, not the paused Gig master [else stop]
// [if] the light player stops (Gig is back) [then] the master tap returns to the Gig master bus [else stop]
// [if] the Gig graph is gone (Library hold released) [then] the tap stays on the light player's bus instead of reporting no master [else stop]
// [if] the light player plays a track [then] every source reaches the destination through one output bus it exposes as a tap, and the tap clears when its context is released [else stop]
import assert from 'node:assert/strict';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const choice = await loadTypeScriptModule('src/lib/sets/master-mix-tap-choice.ts');
const playerMod = await loadTypeScriptModule('src/lib/library/library-preview-player.ts');

const GIG = { name: 'gig master' };
const LIGHT = { name: 'light bus' };

test('while the light player plays, the tap follows it', () => {
	assert.deepEqual(
		choice.chooseMasterMixTap(() => GIG, LIGHT, true),
		{ source: 'light', point: LIGHT }
	);
});

test('a carried room never builds the Gig graph just to pass it over', () => {
	let built = 0;
	choice.chooseMasterMixTap(() => ((built += 1), GIG), LIGHT, true);
	assert.equal(built, 0);
});

test('when the light player stops, the tap returns to the Gig master', () => {
	assert.deepEqual(
		choice.chooseMasterMixTap(() => GIG, LIGHT, false),
		{ source: 'gig', point: GIG }
	);
	assert.deepEqual(
		choice.chooseMasterMixTap(() => GIG, null, false),
		{ source: 'gig', point: GIG }
	);
});

test('with the Gig graph gone, the light bus is still recorded', () => {
	assert.deepEqual(
		choice.chooseMasterMixTap(() => null, LIGHT, false),
		{ source: 'light', point: LIGHT }
	);
	assert.equal(
		choice.chooseMasterMixTap(() => null, null, true),
		null
	);
});

function _player() {
	const connects = [];
	const contexts = [];
	const createContext = () => {
		const ctx = {
			currentTime: 0,
			destination: 'dest',
			decodeAudioData: async () => ({ duration: 200 }),
			createBufferSource: () => ({
				buffer: null,
				onended: null,
				connect: (to) => connects.push(['source', to]),
				start() {},
				stop() {},
				disconnect() {}
			}),
			createGain: () => {
				const g = {
					gain: { setValueCurveAtTime() {} },
					connect: (to) => connects.push(['bus', to]),
					disconnect() {}
				};
				return g;
			},
			getOutputTimestamp: () => ({ contextTime: ctx.currentTime, performanceTime: 1_000 }),
			resume: async () => {},
			close: async () => {}
		};
		contexts.push(ctx);
		return ctx;
	};
	const player = playerMod.createLibraryPreviewPlayer({
		fetchAudio: async () => new ArrayBuffer(8),
		createContext,
		onchange: () => {},
		setInterval: () => 1,
		clearInterval: () => {},
		setTimeout: () => 1,
		clearTimeout: () => {}
	});
	return { player, connects, contexts };
}

test('the light player plays through one output bus it exposes as a tap', async () => {
	const { player, connects, contexts } = _player();
	assert.equal(player.outputTap(), null);
	await player.play('trk', 0.25);
	const tap = player.outputTap();
	assert.ok(tap !== null, 'a playing light player has an output tap');
	assert.equal(tap.context, contexts[0]);
	assert.deepEqual(connects, [
		['bus', 'dest'],
		['source', tap.node]
	]);
	await player.play('trk', 0.5);
	assert.equal(player.outputTap()?.node, tap.node, 'a seek reuses the same bus');
	player.stop();
	assert.equal(player.outputTap(), null);
});
