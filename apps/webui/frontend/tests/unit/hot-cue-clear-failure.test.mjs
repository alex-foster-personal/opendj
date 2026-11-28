import assert from 'node:assert/strict';
import { before, beforeEach, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

let entry;
const stubPath = fileURLToPath(
	new URL('./fixtures/hot-cue-clear-failure-stubs.ts', import.meta.url)
);

before(async () => {
	entry = await loadTypeScriptModule('tests/unit/fixtures/hot-cue-clear-failure-entry.ts', {
		alias: {
			'$lib/rb/performance-ipc.svelte': stubPath,
			'$lib/stores.svelte': stubPath
		}
	});
});

beforeEach(() => {
	entry.resetStubs(new Error('409 stale revision'));
});

function deckFixture(stableId = 'track-hot-cue-fixture') {
	return {
		stable_id: stableId,
		position_ms: 48_000,
		hot_cue_revisions: {
			A: 'rev-a',
			B: 'rev-b',
			C: 'rev-c',
			D: 'rev-d',
			E: 'rev-e',
			F: 'rev-f',
			G: 'rev-g',
			H: 'rev-h'
		},
		hot_cues: [
			{
				slot: 'A',
				in_ms: 12_345,
				out_ms: null,
				is_loop: false,
				beat_loop_size: null,
				color_table_index: 3,
				comment: 'Intro vocal'
			}
		]
	};
}

test("[if] clearHotCueAt('A') is refused [then] it rethrows, names the error, and preserves cue data", async () => {
	const deck = deckFixture();
	const cueBefore = structuredClone(deck.hot_cues);
	const revisionsBefore = structuredClone(deck.hot_cue_revisions);
	const originalCue = deck.hot_cues[0];
	const actions = entry.createDeckHotCueActions(
		() => 1,
		() => deck
	);

	const refusal = new Error('409 stale revision');
	entry.resetStubs(refusal);
	await assert.rejects(actions.clearHotCueAt('A'), (error) => error === refusal);

	assert.deepEqual(entry.getDispatchedCommands(), [
		{ type: 'hot_cue_clear', deck: 1, slot: 'A', revision: 'rev-a' }
	]);
	assert.deepEqual(entry.getRecordedToasts(), [
		{ message: 'Hot cue A clear failed - 409 stale revision', type: 'error' }
	]);
	assert.deepEqual(deck.hot_cues, cueBefore);
	assert.deepEqual(deck.hot_cue_revisions, revisionsBefore);
	assert.equal(deck.hot_cues[0], originalCue);
});

test("[if] restoreHotCueAt('A', revision, id) is refused [then] it rethrows and names restore", async () => {
	const deck = deckFixture();
	const actions = entry.createDeckHotCueActions(
		() => 1,
		() => deck
	);
	const refusal = new Error('409 stale revision');
	entry.resetStubs(refusal);

	await assert.rejects(
		actions.restoreHotCueAt('A', 'restore-rev-a', 'reversal-a'),
		(error) => error === refusal
	);

	assert.deepEqual(entry.getDispatchedCommands(), [
		{
			type: 'hot_cue_restore',
			deck: 1,
			slot: 'A',
			revision: 'restore-rev-a',
			reversal_id: 'reversal-a'
		}
	]);
	assert.deepEqual(entry.getRecordedToasts(), [
		{ message: 'Hot cue A restore failed - 409 stale revision', type: 'error' }
	]);
});

test("[if] the deck has stable_id null [then] clearHotCueAt('A') rejects before dispatch", async () => {
	const deck = deckFixture(null);
	const cueBefore = structuredClone(deck.hot_cues);
	const revisionsBefore = structuredClone(deck.hot_cue_revisions);
	const actions = entry.createDeckHotCueActions(
		() => 1,
		() => deck
	);

	await assert.rejects(actions.clearHotCueAt('A'), { message: 'hot cue A: deck is not loaded' });

	assert.deepEqual(entry.getDispatchedCommands(), []);
	assert.deepEqual(entry.getRecordedToasts(), []);
	assert.deepEqual(deck.hot_cues, cueBefore);
	assert.deepEqual(deck.hot_cue_revisions, revisionsBefore);
});
