// requirement: FT-16587
// A running set recording survives Gig -> Library -> Gig: the remounted
// recording rail re-reads the server's recorder state and keeps polling it.
import assert from 'node:assert/strict';
import { after, before, describe, test } from 'node:test';

import { bundleRecorderStatusRetryClient } from './mount-svelte-client.mjs';
import { installQualityBadgeDom } from './quality-badge-client-harness.mjs';

const recording = (elapsed) => ({
	active: true,
	session_id: 'sess-1',
	pid: 1,
	owned: true,
	recoverable: false,
	capture: 'recording',
	capture_error: null,
	capture_source: 'none',
	elapsed_s: elapsed,
	audio_bytes: elapsed * 100000
});

describe('FT-16587 recording rail follows the server across a remount', { concurrency: 1 }, () => {
	let client;
	let teardownDom;
	before(async () => {
		teardownDom = installQualityBadgeDom();
		client = await bundleRecorderStatusRetryClient();
	});
	after(() => teardownDom?.());

	async function settle() {
		for (let i = 0; i < 20; i += 1) {
			await new Promise((resolve) => setImmediate(resolve));
			client.flushSync();
		}
	}

	// [if] the Gig rail unmounts and a new one mounts while recording [then] the new rail reads status at once and keeps polling every 3 s.
	// [if] the remounted rail polls [then] each read returns the server's growing elapsed time, never a page-local counter.
	// [if] the last rail unmounts [then] polling stops.
	test('remounted rail seeds from the server and keeps polling', async (t) => {
		let elapsed = 2;
		const reads = [];
		t.mock.method(globalThis, 'fetch', async (request) => {
			assert.equal(new URL(request.url).pathname, '/api/sets/recorder');
			reads.push(elapsed);
			return new Response(JSON.stringify(recording(elapsed)), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			});
		});
		t.mock.timers.enable({ apis: ['setTimeout'] });
		t.after(() => {
			t.mock.timers.reset();
			t.mock.restoreAll();
		});
		const mountRail = async () => {
			const target = document.createElement('div');
			document.body.appendChild(target);
			const instance = client.mount(client.RecorderHarness, { target, props: {} });
			await settle();
			return async () => {
				await client.unmount(instance);
				target.remove();
				await settle();
			};
		};

		const unmountFirst = await mountRail();
		assert.equal(reads.length, 1, 'first rail reads status on mount');
		await unmountFirst(); // Gig -> Library

		elapsed = 50;
		const unmountSecond = await mountRail(); // Library -> Gig
		assert.equal(reads.length, 2, 'remounted rail re-reads the server state at once');
		for (let i = 0; i < 3; i += 1) {
			elapsed += 3;
			t.mock.timers.tick(3000);
			await settle();
		}
		assert.equal(reads.length, 5, 'remounted rail keeps polling the server every 3 s');
		assert.deepEqual(reads.slice(1), [50, 53, 56, 59]);

		await unmountSecond();
		t.mock.timers.tick(30000);
		await settle();
		assert.equal(reads.length, 5, 'no rail mounted, no polling');
	});
});
