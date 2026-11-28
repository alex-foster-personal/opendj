/**
 * SETNOTE-16256: the Set notes pad resizes from every edge and corner.
 *
 * [if] a dragged edge does not follow the pointer, an opposite edge moves, the pad
 * shrinks under 220 x 160, or it grows past the window [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const { resizePadBox, PAD_EDGES } = await loadTypeScriptModule('src/lib/set-notes/resize.ts');
const START = { x: 100, y: 100, w: 340, h: 380 };
const LIMITS = { viewportW: 1280, viewportH: 800, minW: 220, minH: 160 };

test('each edge moves only its own sides', () => {
	assert.deepEqual(resizePadBox(START, 'e', 50, 999, LIMITS), { x: 100, y: 100, w: 390, h: 380 });
	assert.deepEqual(resizePadBox(START, 's', 999, 40, LIMITS), { x: 100, y: 100, w: 340, h: 420 });
	assert.deepEqual(resizePadBox(START, 'w', -30, 999, LIMITS), { x: 70, y: 100, w: 370, h: 380 });
	assert.deepEqual(resizePadBox(START, 'n', 999, 20, LIMITS), { x: 100, y: 120, w: 340, h: 360 });
});

test('each corner moves its two sides', () => {
	assert.deepEqual(resizePadBox(START, 'se', 10, 20, LIMITS), { x: 100, y: 100, w: 350, h: 400 });
	assert.deepEqual(resizePadBox(START, 'nw', -10, -20, LIMITS), { x: 90, y: 80, w: 350, h: 400 });
	assert.deepEqual(resizePadBox(START, 'ne', 10, -20, LIMITS), { x: 100, y: 80, w: 350, h: 400 });
	assert.deepEqual(resizePadBox(START, 'sw', -10, 20, LIMITS), { x: 90, y: 100, w: 350, h: 400 });
});

test('the pad never shrinks under its minimum, and the far edge stays put', () => {
	for (const edge of PAD_EDGES) {
		const box = resizePadBox(
			START,
			edge,
			edge.includes('w') ? 2000 : -2000,
			edge.includes('n') ? 2000 : -2000,
			LIMITS
		);
		assert.ok(box.w >= 220 && box.h >= 160, `${edge}: ${JSON.stringify(box)}`);
	}
	const fromWest = resizePadBox(START, 'w', 2000, 0, LIMITS);
	assert.equal(fromWest.x + fromWest.w, START.x + START.w, 'the east edge stays');
	const fromNorth = resizePadBox(START, 'n', 0, 2000, LIMITS);
	assert.equal(fromNorth.y + fromNorth.h, START.y + START.h, 'the south edge stays');
});

test('the pad stays inside the window', () => {
	for (const edge of PAD_EDGES) {
		const box = resizePadBox(
			START,
			edge,
			edge.includes('w') ? -5000 : 5000,
			edge.includes('n') ? -5000 : 5000,
			LIMITS
		);
		assert.ok(box.x >= 0 && box.y >= 0, `${edge} left or top: ${JSON.stringify(box)}`);
		assert.ok(
			box.x + box.w <= 1280 && box.y + box.h <= 800,
			`${edge} right or bottom: ${JSON.stringify(box)}`
		);
	}
});
