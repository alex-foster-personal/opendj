// requirement STEM-15943: malformed cloud transfer counters never reach the deck
// as an impossible file count or byte text (#15594, parent #12462).
//
// [if] files_done is past files_total or negative [then] the count is clamped into 0..files_total
// [if] files_total is not a positive finite number [then] the label is a plain FETCHING STEMS
// [if] bytes_done is negative or not finite [then] the tip carries no MB, NaN or Infinity text
// [if] a valid progress follows a malformed one [then] its view is exactly what main gave before
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let view;
let graph;

before(async () => {
	view = await loadTypeScriptModule('src/lib/rb/stem-status.ts');
	graph = await loadTypeScriptModule('src/lib/rb/stem-graph.ts');
});

function fetchingView(progress) {
	return view.stemStatusView(
		graph.loadingStemDeckState({ phase: 'fetching', progress, reason: null })
	);
}

test('files_done past the total or below zero is clamped into the count', () => {
	assert.equal(
		fetchingView({ files_total: 3, files_done: 7, bytes_done: 1_048_576 }).label,
		'FETCHING STEMS 3/3'
	);
	assert.equal(
		fetchingView({ files_total: 3, files_done: -2, bytes_done: 1_048_576 }).label,
		'FETCHING STEMS 0/3'
	);
});

test('a bad total reads as no count, and bad bytes leave the byte text out', () => {
	for (const files_total of [0, -1, Number.NaN, Number.POSITIVE_INFINITY]) {
		const out = fetchingView({ files_total, files_done: 1, bytes_done: 1_048_576 });
		assert.equal(out.label, 'FETCHING STEMS', `files_total ${files_total}`);
	}
	for (const bytes_done of [-5, Number.NaN, Number.POSITIVE_INFINITY]) {
		for (const files_total of [3, Number.NaN]) {
			const out = fetchingView({ files_total, files_done: 1, bytes_done });
			assert.doesNotMatch(
				out.tip,
				/MB|NaN|Infinity/,
				`bytes_done ${bytes_done}, files_total ${files_total}`
			);
		}
	}
});

test('a valid progress after a malformed one reads exactly as before', () => {
	fetchingView({ files_total: Number.NaN, files_done: -2, bytes_done: -5 });
	assert.deepEqual(fetchingView({ files_total: 5, files_done: 2, bytes_done: 12_900_000 }), {
		name: 'fetching',
		label: 'FETCHING STEMS 2/5',
		tip:
			"Fetching this track's stems from the cloud: 2 of 5 files, 12.3 MB so far. " +
			'The deck already plays; the stem buttons switch on when this finishes.',
		action: null,
		busy: true
	});
});
