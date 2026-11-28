// requirement: TRACKIFY-16472
// [if] a track is queued [then] it plays before the playlist, whatever the shuffle mode, [else stop].
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const row = (stable_id, key = '8A', bpm = 124, file_exists = true) => ({
	stable_id,
	key,
	bpm,
	file_exists,
	title: `T ${stable_id}`,
	artist: null
});

const base = (over = {}) => ({
	mode: 'off',
	feed: [row('a'), row('b'), row('c'), row('d')],
	queue: [],
	shuffle_order: [],
	played_ids: new Set(),
	quarantined_ids: new Set(),
	current_id: 'a',
	context_id: null,
	current_key: '8A',
	current_bpm: 124,
	min_tempo_ratio: 0.84,
	max_tempo_ratio: 1.16,
	maximize_reach: false,
	...over
});

const ids = (rows) => rows.map((r) => r.stable_id);

describe('trackify up-next planner (PLAY-16457)', () => {
	it('shuffle off plays the playlist in order after the current track', async () => {
		const mod = await loadTypeScriptModule('src/lib/rb/trackify-queue.ts');
		assert.deepEqual(ids(mod.planTrackifyUpNext(base(), 10)), ['b', 'c', 'd']);
	});

	it('the queue plays first, in order, then the playlist continues from the last queued track', async () => {
		const mod = await loadTypeScriptModule('src/lib/rb/trackify-queue.ts');
		const plan = mod.planTrackifyUpNext(base({ queue: [row('c'), row('x')] }), 10);
		assert.deepEqual(ids(plan), ['c', 'x', 'b', 'd']);
	});

	it('a quarantined queued row is skipped, and the plan never repeats or names the current track', async () => {
		const mod = await loadTypeScriptModule('src/lib/rb/trackify-queue.ts');
		const plan = mod.planTrackifyUpNext(
			base({ queue: [row('c')], quarantined_ids: new Set(['c']), played_ids: new Set(['b']) }),
			10
		);
		assert.deepEqual(ids(plan), ['d']);
	});

	it('shuffle walks the epoch permutation, skipping played, missing and current rows', async () => {
		const mod = await loadTypeScriptModule('src/lib/rb/trackify-queue.ts');
		const feed = [row('a'), row('b'), row('c', '8A', 124, false), row('d')];
		const plan = mod.planTrackifyUpNext(
			base({
				mode: 'shuffle',
				feed,
				shuffle_order: ['c', 'a', 'd', 'b'],
				played_ids: new Set(['b'])
			}),
			10
		);
		assert.deepEqual(ids(plan), ['d']);
	});

	it('smart shuffle picks a harmonic, tempo-fit row before an out-of-key one', async () => {
		const mod = await loadTypeScriptModule('src/lib/rb/trackify-queue.ts');
		const feed = [row('a'), row('far', '3B', 124), row('near', '9A', 125)];
		const plan = mod.planTrackifyUpNext(base({ mode: 'smart', feed }), 1);
		assert.deepEqual(ids(plan), ['near']);
	});

	it('the shuffle permutation keeps every id exactly once and follows the injected random', async () => {
		const mod = await loadTypeScriptModule('src/lib/rb/trackify-queue.ts');
		const order = mod.shuffledTrackifyOrder([row('a'), row('b'), row('c')], () => 0);
		assert.deepEqual([...order].sort(), ['a', 'b', 'c']);
		assert.deepEqual(order, ['b', 'c', 'a']);
	});

	it('only the three Spotify modes are accepted', async () => {
		const mod = await loadTypeScriptModule('src/lib/rb/trackify-queue.ts');
		assert.deepEqual([...mod.TRACKIFY_SHUFFLE_MODES], ['off', 'shuffle', 'smart']);
		assert.equal(mod.isTrackifyShuffleMode('smart'), true);
		assert.equal(mod.isTrackifyShuffleMode('repeat'), false);
	});
});
