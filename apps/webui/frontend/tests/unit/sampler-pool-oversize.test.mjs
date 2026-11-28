/**
 * Issue #15950: a sampler clip whose decoded buffer is larger than the pool budget is kept after
 * its decode, so repeated presses of one long pad decode once; the next store evicts it as the
 * oldest unpinned entry.
 *
 * Regression lines:
 * - if an oversize slot is asked for twice then one fetch and one decode happen
 * - if a small slot is decoded after the oversize clip then the oversize clip goes (unless pinned) and the pool is back within budget
 * - if clips that fit are decoded past the budget then the least recently used still goes first
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let P;
before(async () => {
	P = await loadTypeScriptModule('src/lib/player/sampler/sampler-pool.ts');
});

// Slot `big` decodes to 1000 stereo frames (8000 B), every other slot to 100 (800 B).
const BUDGET = 2000;
const harness = (pinned = new Set()) => {
	const fetches = [];
	const decodes = [];
	const fetch = async (slotId) => {
		fetches.push(slotId);
		return new ArrayBuffer(slotId === 'big' ? 32 : 16);
	};
	const ctx = {
		sampleRate: 48000,
		decodeAudioData: async (bytes) => {
			decodes.push(bytes.byteLength);
			return { length: bytes.byteLength === 32 ? 1000 : 100, numberOfChannels: 2 };
		}
	};
	return { pool: new P.SamplerClipPool(fetch, () => pinned, BUDGET), ctx, fetches, decodes };
};
const slot = (slot_id) => ({
	slot_id,
	vector: null,
	stems_ready: true,
	stem_parts: null,
	in_ms: 10_000,
	out_ms: 12_000
});

test('if an oversize slot is asked for twice then one fetch and one decode happen', async () => {
	/** [if] a slot whose decoded buffer is larger than the budget is asked for twice [then] one fetch and one decode happen, [else stop]. */
	const h = harness();
	const big = await h.pool.buffer(slot('big'), h.ctx);
	assert.ok(P.bufferBytes(big) > BUDGET);
	assert.equal(await h.pool.buffer(slot('big'), h.ctx), big);
	assert.deepEqual([h.fetches, h.decodes.length], [['big'], 1]);
});

test('if a small slot is decoded after the oversize clip then the oversize clip goes and the pool fits', async () => {
	/** [if] the oversize clip is in the pool and a second, small slot is decoded [then] the oversize clip is evicted unless pinned and the pool is back within budget, [else stop]. */
	const h = harness();
	await h.pool.buffer(slot('big'), h.ctx);
	assert.deepEqual(h.pool.keys().map(P.slotIdOfPoolKey), ['big']);
	await h.pool.buffer(slot('a'), h.ctx);
	assert.deepEqual(h.pool.keys().map(P.slotIdOfPoolKey), ['a']);
	assert.ok(h.pool.bytes() <= BUDGET);

	const pinned = harness(new Set(['big']));
	await pinned.pool.buffer(slot('big'), pinned.ctx);
	await pinned.pool.buffer(slot('a'), pinned.ctx);
	assert.ok(pinned.pool.keys().map(P.slotIdOfPoolKey).includes('big'));
});

test('if clips that fit are decoded past the budget then the least recently used still goes first', async () => {
	/** [if] clips that fit are decoded past the budget [then] the least recently used unpinned clip goes and the newest stays, [else stop]. */
	const h = harness();
	for (const id of ['a', 'b', 'c']) await h.pool.buffer(slot(id), h.ctx);
	assert.deepEqual(h.pool.keys().map(P.slotIdOfPoolKey), ['b', 'c']);
	assert.ok(h.pool.bytes() <= BUDGET);
});
