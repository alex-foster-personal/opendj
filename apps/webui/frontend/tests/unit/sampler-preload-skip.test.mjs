// requirement: EDGESAMP-15418
/**
 * EDGESAMP-15418 (sampler-preload-skip-missing): the sampler preloader stops asking for slots whose source
 * audio is not on this machine (404 CLOUD_ASSET_UNAVAILABLE or AUDIO_NOT_FOUND), so dozens of
 * doomed fetches and "sampler residency failed" errors no longer repeat on every residency pass.
 * A real press still asks and still fails loudly; any other preload error is still reported.
 *
 * Regression lines:
 * - if a preload gets a "not on this machine" 404 then the slot is not preloaded again and no error is reported
 * - if a press asks for a refused slot then it still fetches and still throws
 * - if a press later succeeds then the slot is preloaded again
 * - if a preload fails any other way then onError gets it every time
 * - if a warm (bytes only) preload is refused then the slot is skipped next time
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let P;
before(async () => {
	P = await loadTypeScriptModule('src/lib/player/sampler/sampler-pool.ts');
});

const missing = (code) =>
	new P.SamplerApiError(404, JSON.stringify({ detail: { code, message: 'x' } }), 'clip');

const harness = (failFor) => {
	const fetches = [];
	const errors = [];
	const fetch = async (slotId) => {
		fetches.push(slotId);
		const e = failFor.get(slotId);
		if (e !== undefined) throw e;
		return new ArrayBuffer(16);
	};
	const ctx = {
		sampleRate: 48000,
		decodeAudioData: async () => ({ length: 100, numberOfChannels: 2 })
	};
	const pool = new P.SamplerClipPool(fetch, () => new Set(), P.HOT_POOL_BYTES);
	const promote = (ids, tier = 'hot') =>
		pool.promote(
			ids.map((id) => ({ slot: slot(id), tier })),
			ctx,
			(e) => errors.push(e)
		);
	return { pool, ctx, fetches, errors, promote };
};
const slot = (slot_id) => ({
	slot_id,
	vector: null,
	stems_ready: false,
	stem_parts: null,
	in_ms: 10_000,
	out_ms: 12_000
});
const settle = () => new Promise((r) => setTimeout(r, 0));

test('if a clip answers a not-on-this-machine 404 then it is a refusal, and nothing else is', () => {
	/** [if] the error is 404 CLOUD_ASSET_UNAVAILABLE or AUDIO_NOT_FOUND [then] it is a refusal and every other error is not, [else stop]. */
	assert.equal(P.isNotOnThisMachine(missing('CLOUD_ASSET_UNAVAILABLE')), true);
	assert.equal(P.isNotOnThisMachine(missing('AUDIO_NOT_FOUND')), true);
	assert.equal(P.isNotOnThisMachine(missing('TRACK_NOT_FOUND')), false);
	assert.equal(P.isNotOnThisMachine(new P.SamplerApiError(404, 'not json', 'clip')), false);
	const body = JSON.stringify({ detail: { code: 'CLOUD_ASSET_UNAVAILABLE' } });
	assert.equal(P.isNotOnThisMachine(new P.SamplerApiError(500, body, 'clip')), false);
	assert.equal(P.isNotOnThisMachine(new Error('CLOUD_ASSET_UNAVAILABLE')), false);
});

test('if a preload gets a not-on-this-machine 404 then the slot is not preloaded again and no error is reported', async () => {
	/** [if] slot a is refused on the first residency pass [then] later passes skip it silently while b still loads, [else stop]. */
	const h = harness(new Map([['a', missing('CLOUD_ASSET_UNAVAILABLE')]]));
	await h.promote(['a', 'b']);
	await h.promote(['a', 'b']);
	await h.promote(['a', 'b']);
	assert.deepEqual(h.fetches, ['a', 'b']);
	assert.deepEqual(h.errors, []);
	assert.deepEqual(h.pool.refused(), ['a']);
});

test('if a press asks for a refused slot then it still fetches and still throws, and a later success preloads it again', async () => {
	/** [if] a refused slot is pressed [then] the press fetches and throws, and once a press succeeds the preloader takes it back, [else stop]. */
	const fail = new Map([['a', missing('AUDIO_NOT_FOUND')]]);
	const h = harness(fail);
	await h.promote(['a']);
	await assert.rejects(h.pool.buffer(slot('a'), h.ctx), P.SamplerApiError);
	assert.deepEqual(h.fetches, ['a', 'a']);
	fail.delete('a'); // the audio was downloaded
	await h.pool.buffer(slot('a'), h.ctx);
	assert.deepEqual(h.pool.refused(), []);
});

test('if a preload fails any other way then onError gets it every time', async () => {
	/** [if] a preload fails with a 500 or a plain error [then] it is reported on every pass and retried, [else stop]. */
	const boom = new P.SamplerApiError(500, 'boom', 'clip');
	const h = harness(
		new Map([
			['a', boom],
			['b', new Error('decode broke')]
		])
	);
	await h.promote(['a', 'b']);
	await h.promote(['a', 'b']);
	assert.equal(h.errors.length, 4);
	assert.deepEqual(h.fetches, ['a', 'b', 'a', 'b']);
	assert.deepEqual(h.pool.refused(), []);
});

test('if a warm (bytes only) preload is refused then the slot is skipped next time', async () => {
	/** [if] a warm preload of a gets CLOUD_ASSET_UNAVAILABLE [then] the next warm pass does not fetch a and nothing is reported, [else stop]. */
	const h = harness(new Map([['a', missing('CLOUD_ASSET_UNAVAILABLE')]]));
	await h.promote(['a'], 'warm');
	await settle();
	await h.promote(['a'], 'warm');
	await settle();
	assert.deepEqual(h.fetches, ['a']);
	assert.deepEqual(h.errors, []);
});
