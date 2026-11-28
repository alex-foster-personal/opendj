// requirement: DECKUX-16564
// [if] the master click track paints a frame [then] the heap does not grow per frame (no per-beat or per-frame allocation)
// Its own file: in a shared process other tests feed the painter many object shapes, and the
// deoptimised code that follows boxes numbers, which measures the test, not the painter.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

test('a click-track frame allocates nothing once warm', async () => {
	const render = await loadTypeScriptModule('src/lib/components/rb/wave/wave-playhead-render.ts');
	const beatS = 60 / 128;
	const beats = Array.from({ length: 4000 }, (_, i) => ({
		t: 0.2 + i * beatS,
		n: (i % 4) + 1,
		bpm: 128
	}));
	const noop = () => {};
	const ctx = {
		save: noop,
		restore: noop,
		beginPath: noop,
		moveTo: noop,
		lineTo: noop,
		stroke: noop,
		strokeStyle: '',
		lineWidth: 1
	};
	const position = 0.2 + 2000 * beatS;
	const overlay = {
		masterBeats: beats,
		masterPositionSec: position,
		followerPositionSec: position,
		masterPitch: 1,
		followerPitch: 1,
		phraseAnchorIndex: 0
	};
	const tLeft = position - 5;
	const frame = () => render.drawMasterGridGhost(ctx, overlay, tLeft, 100, 1000, 80, true);
	for (let i = 0; i < 20_000; i += 1) frame();
	// Best of 5 rounds: a GC inside a round reads negative and is skipped.
	let best = Infinity;
	for (let round = 0; round < 5; round += 1) {
		const before = process.memoryUsage().heapUsed;
		for (let i = 0; i < 20_000; i += 1) frame();
		const grown = (process.memoryUsage().heapUsed - before) / 20_000;
		if (grown >= 0) best = Math.min(best, grown);
	}
	assert.ok(best < 16, `heap grew ${best.toFixed(1)} bytes per frame`);
});
