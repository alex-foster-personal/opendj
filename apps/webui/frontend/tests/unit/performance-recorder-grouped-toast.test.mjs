// requirement: SET-13
// #15627: the REC rail raises one grouped toast once the daemon stays silent, and starts over after a good read.
import assert from 'node:assert/strict';
import { after, before, describe, mock, test } from 'node:test';

import { bundleRecorderStatusRetryClient } from './mount-svelte-client.mjs';
import { installQualityBadgeDom } from './quality-badge-client-harness.mjs';

if (typeof test.configure === 'function') {
	test.configure({ concurrency: 1 });
}

const GROUP = 'rec-status-unreachable';
const IDLE = {
	active: false,
	capture: 'none',
	capture_error: null,
	owned: false,
	pid: null,
	recoverable: false,
	session_id: null
};

/**
 * The rail's chrome is one per page and its polling effects belong to the first rail
 * mounted, so the whole file drives ONE mounted rail: each case swaps the answers `fetch`
 * gives and opens with an answered read, which zeroes the unreachable count as a fresh
 * page would have it.
 */
describe('REC rail grouped unreachable toast', { concurrency: 1 }, () => {
	let client;
	let teardownDom;
	let target;
	let instance;
	/** One entry per status read: 'unreachable' (fetch rejects), 'ok' or 'answered' (a 500). */
	let script = [];
	let reads = [];

	before(async () => {
		teardownDom = installQualityBadgeDom();
		client = await bundleRecorderStatusRetryClient({ sharedToasts: true });
		mock.method(globalThis, 'fetch', async (request) => {
			assert.equal(new URL(request.url).pathname, '/api/sets/recorder');
			const kind = script[reads.length] ?? 'unreachable';
			reads.push(kind);
			if (kind === 'unreachable') throw new TypeError('Load failed');
			if (kind === 'ok') return Response.json(IDLE);
			return Response.json({ detail: 'recorder exploded' }, { status: 500 });
		});
		mock.timers.enable({ apis: ['setTimeout'] });
		script = ['ok'];
		target = document.createElement('div');
		document.body.appendChild(target);
		instance = client.mount(client.RecorderHarness, {
			target,
			props: { initiallyRecordable: true }
		});
		await settle();
		assert.deepEqual(reads, ['ok'], 'the mount reads REC status once');
	});

	after(async () => {
		await client.unmount(instance);
		target.remove();
		mock.timers.reset();
		mock.restoreAll();
		teardownDom?.();
	});

	/**
	 * Drain the real HTTP promise chain and Svelte effects without advancing the timer clock.
	 * A `Response` body is read on real macrotasks, so this yields to `setImmediate` too.
	 */
	async function settle() {
		for (let i = 0; i < 20; i += 1) {
			await new Promise((resolve) => setImmediate(resolve));
			client.flushSync();
		}
	}

	/** Advance past the longest retry or poll delay (8 s), so exactly one more read runs. */
	async function nextRead() {
		const before = reads.length;
		mock.timers.tick(8000);
		await settle();
		assert.equal(reads.length, before + 1, 'one advance runs exactly one status read');
	}

	/** Start a case: its reads follow one answered read, with no toast recorded yet. */
	async function startCase(steps) {
		script = ['ok', ...steps];
		reads = [];
		await nextRead();
		client.toastCalls.length = 0;
	}

	const grouped = () => client.toastCalls.filter((args) => args[5] === GROUP);

	// [if] the daemon stays silent for 5 reads [then] exactly one grouped toast names the cause.
	test('five unreachable reads raise exactly one grouped toast naming the cause', async () => {
		await startCase(Array(5).fill('unreachable'));
		for (let i = 0; i < 5; i += 1) await nextRead();
		assert.equal(client.toastCalls.length, 1, JSON.stringify(client.toastCalls.map((a) => a[0])));
		const [message, kind, , cause, , group] = client.toastCalls[0];
		assert.equal(group, GROUP);
		assert.equal(kind, 'error');
		assert.ok(cause instanceof TypeError);
		assert.match(message, /3 reads in a row.*Load failed/);
	});

	// [if] a good read follows the toast and 3 silent reads follow it [then] one more toast, two in all.
	test('a good read resets the count, so three more silent reads raise a second toast', async () => {
		await startCase([
			'unreachable',
			'unreachable',
			'unreachable',
			'ok',
			'unreachable',
			'unreachable',
			'unreachable'
		]);
		for (let i = 0; i < 3; i += 1) await nextRead();
		assert.equal(grouped().length, 1);
		for (let i = 0; i < 3; i += 1) await nextRead();
		assert.equal(grouped().length, 1, 'two silent reads after recovery are under the limit');
		await nextRead();
		assert.equal(grouped().length, 2);
		assert.equal(client.toastCalls.length, 2);
	});

	// [if] the daemon answers with an error [then] it toasts at once and the silent count does not advance.
	test('an answered error toasts at once and does not count toward the limit', async () => {
		await startCase(['unreachable', 'answered', 'unreachable', 'unreachable']);
		await nextRead();
		await nextRead();
		assert.equal(client.toastCalls.length, 1);
		assert.match(client.toastCalls[0][0], /^REC status failed: /);
		assert.notEqual(client.toastCalls[0][5], GROUP);
		await nextRead();
		await nextRead();
		assert.equal(grouped().length, 0, 'the answered error must not have counted as a silent read');
	});
});
