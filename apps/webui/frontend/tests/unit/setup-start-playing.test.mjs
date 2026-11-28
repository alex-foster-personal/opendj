/**
 * Setup's "Start playing" (issue #16210).
 *
 * Cold first-time users pressed "Start playing" on the Done step and nothing
 * happened; a second press closed the wizard into a library with no sound
 * and no hint. Two causes, both pinned here:
 *
 * 1. The Done step's own analysis sentence said "You can start playing now",
 *    so the button's label was not unique on the page: a lookup by its text
 *    (an agent, a test driver, a screen reader search) found the sentence
 *    first and the click went to a paragraph.
 * 2. The button only closed the wizard. It now also plays the first track
 *    through the library preview player, unless a deck is already playing
 *    (issue #11423: setup must never disturb a live deck).
 *
 * Regression lines:
 * - if the Done step's analysis sentence says "start playing" then a lookup
 *   by the button's label lands on a paragraph and the first click is lost
 * - if Start playing previews while a deck is playing then a live set gets a
 *   second track over it
 * - if Start playing on an empty library calls the player then it plays nothing
 *   and throws instead of closing quietly
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const { analysisFollowup } = await loadTypeScriptModule('src/lib/setup/analysis-followup.ts');
const { playFirstTrackAfterSetup } = await loadTypeScriptModule('src/lib/setup/start-playing.ts');

const ROW = { stable_id: 'trk-1', file_exists: true, is_streaming: false };

function deps(overrides = {}) {
	const played = [];
	return {
		played,
		deps: {
			anyDeckPlaying: () => false,
			firstTrack: async () => ROW,
			preview: (row) => played.push(row.stable_id),
			...overrides
		}
	};
}

test('the Done analysis sentence never repeats the button label "Start playing"', () => {
	const working = analysisFollowup({
		unmapped: 3,
		pending: 3,
		analyzed: 0,
		unreachable: 0,
		job: { running: true, error: null }
	});
	assert.equal(working.state, 'working');
	assert.doesNotMatch(working.message, /start playing/i);
});

test('Start playing previews the first track when no deck is playing', async () => {
	const { played, deps: d } = deps();
	assert.equal(await playFirstTrackAfterSetup(d), 'played');
	assert.deepEqual(played, ['trk-1']);
});

test('Start playing leaves a playing deck alone (#11423)', async () => {
	let asked = false;
	const { played, deps: d } = deps({
		anyDeckPlaying: () => true,
		firstTrack: async () => {
			asked = true;
			return ROW;
		}
	});
	assert.equal(await playFirstTrackAfterSetup(d), 'deck-playing');
	assert.deepEqual(played, []);
	assert.equal(asked, false);
});

test('Start playing on an empty library plays nothing', async () => {
	const { played, deps: d } = deps({ firstTrack: async () => null });
	assert.equal(await playFirstTrackAfterSetup(d), 'no-track');
	assert.deepEqual(played, []);
});
