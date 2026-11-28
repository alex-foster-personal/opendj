// requirement: CRASH-16130
// [if] the app starts with unseen crashes on record [then] it shows ONE quiet info line naming the
//   count and the way to read them, and marks those crashes offered [else stop]
// [if] there are none [then] it shows nothing [else stop]
// [if] the crash list cannot be read [then] it says so once at warn level rather than hiding it [else stop]
import assert from 'node:assert/strict';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const notice = await loadTypeScriptModule('src/lib/crash/crash-launch-notice.ts');

function _deps(listBody, { status = 200 } = {}) {
	const calls = [];
	const toasts = [];
	return {
		calls,
		toasts,
		deps: {
			fetch: async (url, init) => {
				calls.push({ url, method: init?.method ?? 'GET', body: init?.body ?? null });
				if (url.includes('/seen'))
					return new Response(JSON.stringify({ newly_seen: 2 }), { status: 200 });
				return new Response(JSON.stringify(listBody), { status });
			},
			toast: (message, level) => toasts.push({ message, level })
		}
	};
}

test('unseen crashes give one info line and are marked offered', async () => {
	const { calls, toasts, deps } = _deps({ unseen_count: 2, crashes: [{ id: 'a' }, { id: 'b' }] });
	await notice.offerCrashesOnLaunch(deps);
	assert.equal(toasts.length, 1);
	assert.equal(toasts[0].level, 'info');
	assert.match(toasts[0].message, /2 crashes/);
	assert.match(toasts[0].message, /opendj crashes/);
	assert.equal(calls[0].url, '/api/v1/crashes?unseen=true&limit=500');
	assert.deepEqual(JSON.parse(calls[1].body), { ids: ['a', 'b'] });
});

test('no unseen crashes shows nothing and writes nothing', async () => {
	const { calls, toasts, deps } = _deps({ unseen_count: 0, crashes: [] });
	await notice.offerCrashesOnLaunch(deps);
	assert.deepEqual(toasts, []);
	assert.equal(calls.length, 1);
});

test('an unreadable crash list is reported at warn level', async () => {
	const { toasts, deps } = _deps({ detail: 'boom' }, { status: 500 });
	await notice.offerCrashesOnLaunch(deps);
	assert.equal(toasts.length, 1);
	assert.equal(toasts[0].level, 'warn');
	assert.match(toasts[0].message, /crash list/);
});
