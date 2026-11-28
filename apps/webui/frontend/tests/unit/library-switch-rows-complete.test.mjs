/**
 * Rows-complete tracker for a playlist switch (#15557, parent #9418): one
 * report, once, when every visible row has text, strip and artwork.
 *
 * Regression lines:
 *  - if the report fires before the last artwork settles, or more than once,
 *    then the switch reads faster than the DJ saw it
 *  - if an errored or unavailable artwork never settles then the report never
 *    fires for real playlists
 *  - if a settle for another window's row counts then a stale pane completes
 *    the new one
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

const IDS = Array.from({ length: 30 }, (_, i) => `row-${i}`);

function harness(rowIds = IDS) {
	const clock = { t: 1_000 };
	const reports = [];
	const tracker = mod.createRowsCompleteTracker({
		rowIds,
		startMs: 1_000,
		now: () => clock.t,
		onComplete: (timings) => reports.push(timings)
	});
	const at = (ms, fn) => {
		clock.t = 1_000 + ms;
		fn();
	};
	return { tracker, reports, at };
}

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/library-switch-rows-complete.ts');
});

test('a 30-row window reports once with the text, strip and artwork split', () => {
	const { tracker, reports, at } = harness();
	at(10, () => IDS.forEach((id) => tracker.textPainted(id)));
	IDS.forEach((id, i) => at(20 + (i * 20) / 29, () => tracker.stripSettled(id)));
	IDS.forEach((id, i) => at(60 + (i * 60) / 29, () => tracker.artworkSettled(id)));
	assert.deepEqual(reports, [{ total_ms: 120, rows_ms: 10, strips_ms: 40, artwork_ms: 120 }]);
	assert.equal(tracker.complete, true);
});

test('an errored artwork counts when it errors, an unavailable one at its text paint', () => {
	const ids = ['a', 'b', 'c'];
	const { tracker, reports, at } = harness(ids);
	at(10, () => {
		tracker.textPainted('a');
		tracker.textPainted('b');
		tracker.textPainted('c', { artworkAvailable: false });
	});
	at(30, () => ids.forEach((id) => tracker.stripSettled(id)));
	at(50, () => tracker.artworkSettled('a'));
	assert.deepEqual(reports, []);
	at(90, () => tracker.artworkSettled('b')); // the img error handler
	assert.deepEqual(reports, [{ total_ms: 90, rows_ms: 10, strips_ms: 30, artwork_ms: 90 }]);
});

test('settles outside the window or repeated are ignored and the report fires once', () => {
	const ids = ['a', 'b'];
	const { tracker, reports, at } = harness(ids);
	at(5, () => {
		tracker.textPainted('a');
		tracker.textPainted('a');
		tracker.textPainted('elsewhere');
		tracker.stripSettled('elsewhere');
		tracker.artworkSettled('elsewhere');
	});
	at(10, () => ids.forEach((id) => tracker.stripSettled(id)));
	at(20, () => ids.forEach((id) => tracker.artworkSettled(id)));
	assert.deepEqual(reports, []);
	at(25, () => tracker.textPainted('b'));
	at(40, () => {
		tracker.textPainted('b');
		ids.forEach((id) => tracker.artworkSettled(id));
	});
	assert.deepEqual(reports, [{ total_ms: 25, rows_ms: 25, strips_ms: 10, artwork_ms: 20 }]);
});
