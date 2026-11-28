// requirement: TRYER-14982
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let lanes;

before(async () => {
	lanes = await loadTypeScriptModule('src/lib/tryer/tryer-lanes.ts');
});

test('[if] artist and title are present [then] formatTryTrackLabel joins them, [else stop]', () => {
	assert.equal(lanes.formatTryTrackLabel('Ada', 'Burn'), 'Ada - Burn');
});

test('[if] artist is missing or blank [then] formatTryTrackLabel throws, [else stop]', () => {
	for (const artist of [null, undefined, '', '   ']) {
		assert.throws(
			() => lanes.formatTryTrackLabel(artist, 'Title'),
			/missing artist/,
			String(artist)
		);
	}
});

test('[if] title is missing or blank [then] formatTryTrackLabel throws, [else stop]', () => {
	for (const title of [null, undefined, '', '   ']) {
		assert.throws(() => lanes.formatTryTrackLabel('Artist', title), /missing title/, String(title));
	}
});

test('[if] playback stopped on the current chip [then] tryerLanesPlayhead is null, [else stop]', () => {
	assert.equal(lanes.tryerLanesPlayhead('A', 'A', false, 12.5), null);
	assert.equal(lanes.tryerLanesPlayhead('A', 'A', false, 0), null);
});

test('[if] another chip is current while one is playing [then] tryerLanesPlayhead is null, [else stop]', () => {
	assert.equal(lanes.tryerLanesPlayhead('A', 'B', true, 4), null);
});

test('[if] this chip is current and playing [then] tryerLanesPlayhead passes seconds through, [else stop]', () => {
	assert.equal(lanes.tryerLanesPlayhead('A', 'A', true, 9.25), 9.25);
	assert.equal(lanes.tryerLanesPlayhead('A', 'A', true, null), null);
});
