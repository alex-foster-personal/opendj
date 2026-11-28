/**
 * AutoPlay feed-epoch cleanup bounds planner teardown on playlist switch (#13050).
 */
import assert from 'node:assert/strict';
import { after, before, beforeEach, describe, it, mock } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const row = (stable_id, key = '1A', bpm = 120) => ({ stable_id, key, bpm, file_exists: true });

describe('AutoPlay planner cleanup on playlist switch', () => {
	/** @type {Awaited<ReturnType<typeof loadTypeScriptModule>>} */
	let mod;
	/** @type {(() => void) | null} */
	let unregister = null;

	before(async () => {
		mod = await loadTypeScriptModule('src/lib/rb/auto-play.ts');
	});

	beforeEach(() => {
		if (unregister !== null) {
			unregister();
			unregister = null;
		}
	});

	after(() => {
		if (unregister !== null) unregister();
	});

	it('[if] playlist feed epoch changes [then] prompt cleanup runs, [else stop].', async () => {
		// requirement: RBPERFORMANCE-16372
		/** @type {number[]} */
		const epochs = [];
		unregister = mod.registerAutoPlayFeedEpochCleanup((epoch) => {
			epochs.push(epoch);
		});
		const before = mod.getAutoPlayFeedEpoch();
		mod.setAutoPlayTrackFeed('playlist-a', [row('a1'), row('a2')]);
		await new Promise((resolve) => setImmediate(resolve));
		assert.equal(epochs.length, 1);
		assert.equal(epochs[0], before + 1);
		const afterFirst = mod.getAutoPlayFeedEpoch();
		mod.setAutoPlayTrackFeed('playlist-a', [row('a1', '9A', 128), row('a2')]);
		await new Promise((resolve) => setImmediate(resolve));
		assert.equal(
			mod.getAutoPlayFeedEpoch(),
			afterFirst,
			'metadata-only edits must not re-run cleanup'
		);
		assert.equal(epochs.length, 1);
		mod.setAutoPlayTrackFeed('playlist-b', [row('a1', '9A', 128), row('a2')]);
		await new Promise((resolve) => setImmediate(resolve));
		assert.equal(epochs.length, 2);
		assert.equal(epochs[1], afterFirst + 1);
	});

	it('[if] old planner cleanup exceeds its timeout [then] cleanup rejects bounded, [else stop].', async () => {
		// requirement: RBPERFORMANCE-16372
		await assert.rejects(
			mod.withAutoPlayPlannerCleanupTimeout('plan-abort', new Promise(() => {}), 25, {
				setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
				clearTimeout: (handle) =>
					globalThis.clearTimeout(/** @type {ReturnType<typeof globalThis.setTimeout>} */ (handle))
			}),
			(err) => {
				assert.ok(err instanceof mod.AutoPlayPlannerCleanupTimeoutError);
				assert.equal(err.operation, 'plan-abort');
				assert.equal(err.timeoutMs, 25);
				return true;
			}
		);
	});

	it('[if] a later playlist switch follows a timeout [then] the next cleanup still runs, [else stop].', async () => {
		// requirement: RBPERFORMANCE-16372
		/** @type {number[]} */
		const epochs = [];
		let hangFirst = true;
		unregister = mod.registerAutoPlayFeedEpochCleanup((epoch) => {
			epochs.push(epoch);
			if (hangFirst) return new Promise(() => {});
			return undefined;
		});
		mock.timers.enable({ apis: ['setTimeout'] });
		try {
			mod.setAutoPlayTrackFeed('scope-1', [row('t1')]);
			mock.timers.tick(mod.AUTOPLAY_PLANNER_CLEANUP_TIMEOUT_MS);
			await new Promise((resolve) => setImmediate(resolve));
			assert.equal(epochs.length, 1);
			const epochAfterFirst = mod.getAutoPlayFeedEpoch();
			hangFirst = false;
			mod.setAutoPlayTrackFeed('scope-2', [row('t2')]);
			await new Promise((resolve) => setImmediate(resolve));
			assert.equal(epochs.length, 2);
			assert.equal(mod.getAutoPlayFeedEpoch(), epochAfterFirst + 1);
		} finally {
			mock.timers.reset();
		}
	});
});
