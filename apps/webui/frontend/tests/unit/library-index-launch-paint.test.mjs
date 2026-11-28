// requirement: PERF-UI-15762
// PERF-MON16 round 10: a launch paints the library from the browser's cached index copy at once and
// revalidates it with the engine by ETag behind it (stale-while-revalidate).
//
// Regression one-liners:
//   - if a launch with a cached copy waits for the engine before the first paint then broken
//   - if an unchanged revalidation (the engine's 304) parses or swaps the index again then broken
//   - if a changed revalidation does not replace the copy and tell the replaced listeners then broken
//   - if a load made while the revalidation runs starts a second engine request then broken
//   - if a launch with no cached copy does anything but the plain load then broken
//   - if a failed revalidation leaves no way to load a current index then broken
import assert from 'node:assert/strict';
import { before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let index;

before(async () => {
	index = await loadTypeScriptModule('src/lib/rb/library-index.ts');
});

beforeEach(() => {
	index.resetLibraryIndexForTests();
});

function deferred() {
	let resolve;
	let reject;
	const promise = new Promise((res, rej) => {
		resolve = res;
		reject = rej;
	});
	return { promise, resolve, reject };
}

function engine() {
	const calls = { full: 0, revalidations: [] };
	index.setFetchTrackIndexForTests(async () => {
		calls.full += 1;
		return { revision: 'r-full', items: ['x'] };
	});
	return calls;
}

test('a cached copy paints at once, not current, while the engine revalidates it', async () => {
	const calls = engine();
	const check = deferred();
	index.setCachedTrackIndexForTests(
		async () => ({ wire: { revision: 'r1', items: ['a', 'b'] }, etag: '"e1"' }),
		(etag) => {
			calls.revalidations.push(etag);
			return check.promise;
		}
	);
	const first = await index.loadLibraryIndex();
	assert.deepEqual(first.items, ['a', 'b'], 'the first paint is the cached copy');
	assert.equal(
		index.libraryIndexIsCurrent(),
		false,
		'the painted copy is not current until revalidated'
	);
	assert.deepEqual(calls.revalidations, ['"e1"'], 'revalidated by the cached ETag');
	assert.equal(calls.full, 0, 'no plain load beside the revalidation');
	let told = 0;
	index.onLibraryIndexReplaced(() => {
		told += 1;
	});
	check.resolve(null);
	const settled = await index.loadLibraryIndex();
	assert.equal(told, 0, 'an unchanged answer refreshes no view');
	assert.equal(index.libraryIndexIsCurrent(), true);
	assert.equal(
		settled.items,
		first.items,
		'an unchanged answer keeps the very same rows (no second parse)'
	);
});

test('a changed revalidation replaces the copy and tells the replaced listeners, not invalidation', async () => {
	engine();
	let told = 0;
	let invalidated = 0;
	index.onLibraryIndexReplaced(() => {
		told += 1;
	});
	index.onLibraryIndexInvalidated(() => {
		invalidated += 1;
	});
	const check = deferred();
	index.setCachedTrackIndexForTests(
		async () => ({ wire: { revision: 'r1', items: ['a'] }, etag: '"e1"' }),
		() => check.promise
	);
	await index.loadLibraryIndex();
	check.resolve({ revision: 'r2', items: ['a', 'new'] });
	const now = await index.loadLibraryIndex();
	assert.deepEqual(now.items, ['a', 'new']);
	assert.equal(now.revision, 'r2');
	assert.equal(index.libraryIndexIsCurrent(), true);
	assert.equal(told, 1, 'views showing the painted rows were told once to refresh');
	assert.equal(invalidated, 0, 'a replacement is not a library change: nothing is invalidated');
});

test('loads during the revalidation share it instead of asking the engine again', async () => {
	const calls = engine();
	const check = deferred();
	let checks = 0;
	index.setCachedTrackIndexForTests(
		async () => ({ wire: { revision: 'r1', items: ['a'] }, etag: '"e1"' }),
		() => {
			checks += 1;
			return check.promise;
		}
	);
	await index.loadLibraryIndex();
	const during = [index.loadLibraryIndex(), index.loadLibraryIndex()];
	check.resolve(null);
	await Promise.all(during);
	assert.equal(checks, 1);
	assert.equal(calls.full, 0);
});

test('no cached copy: the launch loads exactly as before', async () => {
	const calls = engine();
	let checks = 0;
	index.setCachedTrackIndexForTests(
		async () => null,
		async () => {
			checks += 1;
			return null;
		}
	);
	const first = await index.loadLibraryIndex();
	assert.deepEqual(first.items, ['x']);
	assert.equal(calls.full, 1);
	assert.equal(checks, 0);
	assert.equal(index.libraryIndexIsCurrent(), true);
});

test('a failed revalidation keeps the copy painted and the next load asks the engine', async () => {
	const calls = engine();
	const check = deferred();
	index.setCachedTrackIndexForTests(
		async () => ({ wire: { revision: 'r1', items: ['a'] }, etag: '"e1"' }),
		() => check.promise
	);
	await index.loadLibraryIndex();
	check.reject(new Error('engine restarting'));
	await assert.rejects(index.loadLibraryIndex(), /engine restarting/);
	assert.deepEqual(index.peekLibraryIndex().items, ['a'], 'the painted copy stays for the view');
	const next = await index.loadLibraryIndex();
	assert.deepEqual(next.items, ['x'], 'the next load is a plain engine load');
	assert.equal(calls.full, 1);
	assert.equal(index.libraryIndexIsCurrent(), true);
});

test('only the first load of the page reads the cached copy', async () => {
	engine();
	let reads = 0;
	index.setCachedTrackIndexForTests(
		async () => {
			reads += 1;
			return null;
		},
		async () => null
	);
	await index.loadLibraryIndex();
	index.invalidateLibraryIndex();
	await index.loadLibraryIndex();
	assert.equal(reads, 1);
});
