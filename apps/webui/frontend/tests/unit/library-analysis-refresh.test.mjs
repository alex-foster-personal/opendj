/**
 * The library list refreshes as analysis lands (alpha.3 acceptance, Sat 5 Dec 2026).
 *
 * After a folder import on the 8 GB test Mac the library's BPM and Key columns stayed
 * empty for minutes while keys were already landing: the own-analysis drain
 * publishes `analysis.changed`, and the list listened only for
 * `library.changed`.
 *
 * - if analysis lands and no refresh is asked for then the columns stay empty
 * - if a burst of envelopes asks for one refresh each then a big import
 *   refetches the library hundreds of times
 * - the panel wiring is pinned in library-refresh-coalesce.test.mjs
 *
 * [if] the library list does not follow analysis as it lands [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { before, describe, it } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

function fakeBus() {
	const listeners = new Map();
	return {
		subscribe(topic, fn) {
			listeners.set(topic, fn);
			return () => listeners.delete(topic);
		},
		emit(topic, payload) {
			listeners.get(topic)?.({ topic, payload });
		},
		has: (topic) => listeners.has(topic)
	};
}

function fakeTimers() {
	const queued = [];
	return {
		set(fn, ms) {
			const handle = { fn, ms, cleared: false };
			queued.push(handle);
			return handle;
		},
		clear(handle) {
			handle.cleared = true;
		},
		fire() {
			for (const h of queued.splice(0)) if (!h.cleared) h.fn();
		},
		queued
	};
}

describe('the library list follows analysis as it lands', () => {
	let mod;
	before(async () => {
		mod = await loadTypeScriptModule('src/lib/rb/library-analysis-refresh.ts');
	});

	it('asks for one refresh per window however many tracks land', () => {
		const bus = fakeBus();
		const timers = fakeTimers();
		let refreshes = 0;
		mod.subscribeLibraryAnalysisRefresh(() => (refreshes += 1), bus.subscribe, timers, 2_000);
		for (const lane of ['beatgrid', 'key', 'loudness']) {
			for (let n = 0; n < 50; n += 1) bus.emit('analysis.changed', { stable_id: `t${n}`, lane });
		}
		assert.equal(refreshes, 0, 'nothing before the window closes');
		assert.equal(timers.queued.length, 1, 'one timer for the whole burst');
		timers.fire();
		assert.equal(refreshes, 1);
		bus.emit('analysis.changed', { stable_id: 'late', lane: 'key' });
		timers.fire();
		assert.equal(refreshes, 2, 'a later landing asks again');
	});

	it('unsubscribes and drops a pending refresh', () => {
		const bus = fakeBus();
		const timers = fakeTimers();
		let refreshes = 0;
		const stop = mod.subscribeLibraryAnalysisRefresh(
			() => (refreshes += 1),
			bus.subscribe,
			timers,
			2_000
		);
		bus.emit('analysis.changed', { stable_id: 'a', lane: 'key' });
		stop();
		timers.fire();
		assert.equal(refreshes, 0);
		assert.equal(bus.has('analysis.changed'), false);
	});
});
