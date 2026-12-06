// requirement: PERFMODE-17227
// [if] opening Practice auto-restores the last Gig's rescue snapshot (its decks, playing within 10 minutes) [then] broken
// [if] opening Gig no longer asks for the rescue snapshot [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let restore;
before(async () => {
	restore = await loadTypeScriptModule('src/lib/rb/rescue-restore.svelte.ts');
});

function recordingFetch() {
	const urls = [];
	const fetchFn = async (url) => {
		urls.push(String(url));
		return Response.json({ snapshots: [] });
	};
	return { urls, fetchFn };
}

test('if Practice asks for the rescue snapshot on open, then broken', async () => {
	const { urls, fetchFn } = recordingFetch();
	const restored = await restore.runPerformanceRescueAutoRestore({
		location: { pathname: '/performance', search: '?context=practice' },
		fetch: fetchFn,
		storage: { getItem: () => null, removeItem: () => {} }
	});
	assert.equal(restored, false);
	assert.deepEqual(urls, [], 'Practice must not read the rescue ring at all');
});

test('if Gig stops asking for the rescue snapshot on open, then broken', async () => {
	const { urls, fetchFn } = recordingFetch();
	const restored = await restore.runPerformanceRescueAutoRestore({
		location: { pathname: '/performance', search: '?muted=1' },
		fetch: fetchFn,
		storage: { getItem: () => null, removeItem: () => {} }
	});
	assert.equal(restored, false, 'an empty ring restores nothing');
	assert.equal(urls.length, 1);
	assert.match(urls[0], /\/api\/v1\/rescue\/snapshots$/);
});
