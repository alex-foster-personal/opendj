/** OJ-16264: same-tab publishers hand off only after the previous lease closes. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

const { createUiMirrorOwner } = await loadTypeScriptModule('src/lib/rb/ui-mirror-owner.ts');
const flush = () => new Promise((resolve) => setImmediate(resolve));

function deferred() {
	let resolve;
	const promise = new Promise((done) => {
		resolve = done;
	});
	return { promise, resolve };
}

test('full performance owns the mirror until its asynchronous DELETE settles', async () => {
	const owner = createUiMirrorOwner();
	const events = [];
	const deleted = deferred();
	const common = owner.install('common', () => {
		events.push('common:start');
		return async () => {
			events.push('common:stop');
		};
	});
	await flush();
	const performance = owner.install('performance', () => {
		events.push('performance:start');
		return () => {
			events.push('performance:stop');
			return deleted.promise;
		};
	});
	await flush();
	assert.deepEqual(events, ['common:start', 'common:stop', 'performance:start']);
	const stopping = performance();
	assert.equal(events.at(-1), 'performance:stop', 'ticks are revoked synchronously');
	await flush();
	assert.equal(events.at(-1), 'performance:stop', 'common waits for DELETE');
	deleted.resolve();
	await stopping;
	assert.equal(events.at(-1), 'common:start');
	await performance();
	assert.equal(events.at(-1), 'common:start', 'stale cleanup cannot stop its successor');
	await common();
});

test('a cancelled activation stays cancelled and the surviving fallback starts only once', async () => {
	const owner = createUiMirrorOwner();
	const events = [];
	const common = owner.install('common', () => {
		events.push('common');
		return async () => {};
	});
	const performance = owner.install('performance', () => {
		events.push('cancelled');
		return async () => {};
	});
	await performance();
	assert.deepEqual(events, ['common']);
	await common();
});

test('a common request mounted after performance never creates another publisher', async () => {
	const owner = createUiMirrorOwner();
	let commonStarts = 0;
	const performance = owner.install('performance', () => async () => {});
	await flush();
	const common = owner.install('common', () => {
		commonStarts += 1;
		return async () => {};
	});
	await flush();
	assert.equal(commonStarts, 0);
	await common();
	await performance();
	assert.equal(commonStarts, 0);
});
