/**
 * CMDK-16692: pending row-assets retries belong to the highlighted track only.
 */
import assert from 'node:assert/strict';
import { mock, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const STRIP = Buffer.from(new Uint8Array(360).fill(7)).toString('base64');

function rowAnswer(id, pending) {
	return Response.json({
		assets: {
			[id]: {
				preview_b64: STRIP,
				preview_max: 7,
				vocals: { status: 'not_analyzed' }
			}
		},
		pending: pending ? [id] : []
	});
}

async function requestId(input, init) {
	const raw =
		typeof init?.body === 'string'
			? init.body
			: input instanceof Request
				? await input.clone().text()
				: undefined;
	assert.equal(typeof raw, 'string', 'row-assets requests carry a JSON body');
	const body = JSON.parse(raw);
	assert.deepEqual(body.ids?.length, 1, 'preview requests contain one stable id');
	return body.ids[0];
}

const flush = async () => {
	await Promise.resolve();
	await new Promise((resolve) => setImmediate(resolve));
};

async function freshModule(fetchImpl) {
	const previousFetch = globalThis.fetch;
	globalThis.fetch = fetchImpl;
	try {
		const module = await loadTypeScriptModule('src/lib/rb/cmdk-preview-data.svelte.ts', {
			viteApiBase: 'https://cmdk-preview.example.test'
		});
		return { module, restore: () => (globalThis.fetch = previousFetch) };
	} catch (error) {
		globalThis.fetch = previousFetch;
		throw error;
	}
}

test('leaving a pending track clears its timer, while a same-id watch keeps it', async () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	let clears = 0;
	const nativeClearTimeout = globalThis.clearTimeout;
	globalThis.clearTimeout = (handle) => {
		clears += 1;
		nativeClearTimeout(handle);
	};
	const calls = [];
	let restore = () => {};
	try {
		const loaded = await freshModule(async (input, init) => {
			const id = await requestId(input, init);
			calls.push(id);
			return rowAnswer(id, true);
		});
		const module = loaded.module;
		restore = loaded.restore;
		module.watchPreview('a');
		module.requestPreviewAssets('a');
		await flush();
		assert.deepEqual(calls, ['a']);
		module.watchPreview('a');
		mock.timers.tick(module.PENDING_RETRY_MS - 1);
		assert.deepEqual(calls, ['a']);
		mock.timers.tick(1);
		await flush();
		assert.equal(calls.length, 2, 'same-id watch retains the retry');
		module.watchPreview('b');
		assert.ok(clears >= 1, 'leaving the track calls clearTimeout');
		const before = calls.length;
		mock.timers.tick(module.PENDING_RETRY_MS * 2);
		assert.equal(calls.length, before, 'the old track is not polled after departure');
	} finally {
		restore();
		globalThis.clearTimeout = nativeClearTimeout;
		mock.timers.reset();
	}
});

test('a pending response that arrives after departure is capped without rearming a timer', async () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	let resolveAnswer;
	let calls = 0;
	let restore = () => {};
	try {
		const loaded = await freshModule(async (_input, init) => {
			await requestId(_input, init);
			calls += 1;
			return new Promise((resolve) => {
				resolveAnswer = resolve;
			});
		});
		const module = loaded.module;
		restore = loaded.restore;
		module.watchPreview('a');
		module.requestPreviewAssets('a');
		module.watchPreview(null);
		await flush();
		resolveAnswer(rowAnswer('a', true));
		await flush();
		mock.timers.tick(module.PENDING_RETRY_MS * 2);
		assert.equal(calls, 1, 'a late pending answer did not schedule another request');
	} finally {
		restore();
		mock.timers.reset();
	}
});

test('revisiting a capped pending track fetches immediately without a loading flicker', async () => {
	const calls = [];
	const loaded = await freshModule(async (input, init) => {
		const id = await requestId(input, init);
		calls.push(id);
		return rowAnswer(id, true);
	});
	const { module } = loaded;
	try {
		module.watchPreview('a');
		module.requestPreviewAssets('a');
		await flush();
		module.watchPreview(null);
		assert.equal(module.previewAssets('a')?.status, 'ready');
		module.watchPreview('a');
		module.requestPreviewAssets('a');
		assert.equal(module.previewAssets('a')?.status, 'ready');
		await flush();
		assert.deepEqual(calls, ['a', 'a']);
	} finally {
		loaded.restore();
	}
});

test('completion and the retry cap stop polling, and eviction clears a held timer', async () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	const calls = new Map();
	let restore = () => {};
	try {
		const loaded = await freshModule(async (input, init) => {
			const id = await requestId(input, init);
			calls.set(id, (calls.get(id) ?? 0) + 1);
			return rowAnswer(id, id === 'cap' || id === 'held');
		});
		const module = loaded.module;
		restore = loaded.restore;
		module.watchPreview('complete');
		module.requestPreviewAssets('complete');
		await flush();
		assert.equal(calls.get('complete'), 1);
		mock.timers.tick(module.PENDING_RETRY_MS * 2);
		assert.equal(calls.get('complete'), 1, 'a completed response does not retry');

		module.watchPreview('cap');
		module.requestPreviewAssets('cap');
		await flush();
		for (let i = 0; i < module.PENDING_TRIES + 1; i += 1) {
			mock.timers.tick(module.PENDING_RETRY_MS);
			await flush();
		}
		const cappedCalls = calls.get('cap');
		mock.timers.tick(module.PENDING_RETRY_MS * 2);
		assert.equal(calls.get('cap'), cappedCalls, 'the retry cap stops polling');
		module.watchPreview(null);
		module.watchPreview('held');
		module.requestPreviewAssets('held');
		await flush();
		assert.equal(calls.get('held'), 1);
		for (let i = 0; i < 64; i += 1) module.requestPreviewAssets(`evicted-${i}`);
		mock.timers.tick(module.PENDING_RETRY_MS * 2);
		assert.equal(calls.get('held'), 1, 'evicted rows do not leave an extra retry request');
	} finally {
		restore();
		mock.timers.reset();
	}
});

test('a late pending response replaces, rather than overwrites, an existing retry timer', async () => {
	mock.timers.enable({ apis: ['setTimeout'] });
	const pending = [];
	let restore = () => {};
	try {
		const loaded = await freshModule(async (input, init) => {
			const id = await requestId(input, init);
			if (id === 'a') {
				const answer = new Promise((resolve) => pending.push(resolve));
				return answer;
			}
			return rowAnswer(id, false);
		});
		const module = loaded.module;
		restore = loaded.restore;
		module.watchPreview('a');
		module.requestPreviewAssets('a');
		for (let i = 0; i < 64; i += 1) module.requestPreviewAssets(`evicted-${i}`);
		module.requestPreviewAssets('a');
		await flush();
		assert.equal(pending.length, 2);
		pending[1](rowAnswer('a', true));
		pending[0](rowAnswer('a', true));
		await flush();
		mock.timers.tick(module.PENDING_RETRY_MS);
		await flush();
		assert.equal(pending.length, 3, 'only one replacement timer fired');
	} finally {
		restore();
		mock.timers.reset();
	}
});
