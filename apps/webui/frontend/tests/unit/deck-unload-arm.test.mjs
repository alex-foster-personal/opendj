// requirement: ARTUNLOAD-16492
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const { artClickAction, UNLOAD_ARM_WINDOW_MS } = await loadTypeScriptModule(
	'src/lib/rb/deck-unload-arm.ts'
);

test('if a paused deck artwork is clicked then it unloads at once, else broken', () => {
	assert.deepEqual(artClickAction(false, 0, 1_000), { kind: 'unload' });
});

test('if a playing deck artwork is clicked once then it only arms, else broken', () => {
	assert.deepEqual(artClickAction(true, 0, 1_000), {
		kind: 'arm',
		armedUntilMs: 1_000 + UNLOAD_ARM_WINDOW_MS
	});
});

test('if a playing deck artwork is clicked again inside the window then it unloads, else broken', () => {
	assert.deepEqual(artClickAction(true, 4_000, 3_999), { kind: 'unload' });
});

test('if the second click comes after the window then it re-arms instead of unloading, else broken', () => {
	assert.equal(artClickAction(true, 4_000, 4_000).kind, 'arm');
});
