// requirement: PRACTICE-15970
// #15628: the practice route's BROWSE knob and LOAD buttons drive a pure adapter.
// [if] a detent skips, wraps or overruns a row, LOAD dispatches other than once, or an empty list acts [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let practice;

before(async () => {
	practice = await loadTypeScriptModule('src/lib/components/rb/practice/practice-browse.ts');
});

const ROWS = [{ stable_id: 'r1' }, { stable_id: 'r2' }, { stable_id: 'r3' }];

function browse(rows, selectedId) {
	const loads = [];
	const adapter = practice.createPracticeBrowse({
		rows: () => rows,
		selectedId,
		load: (row, deck) => loads.push([row, deck])
	});
	return { adapter, loads };
}

test('one detent selects the next row and the last row holds', () => {
	const { adapter } = browse(ROWS, 'r1');
	adapter.moveSelection(1);
	assert.equal(adapter.selectedId(), 'r2');
	for (let i = 0; i < 3; i += 1) adapter.moveSelection(1);
	assert.equal(adapter.selectedId(), 'r3', 'no wrap past the last row');
	for (let i = 0; i < 5; i += 1) adapter.moveSelection(-1);
	assert.equal(adapter.selectedId(), 'r1', 'no wrap past the first row');
	assert.equal(adapter.emptyReason(), null);
});

test('LOAD calls load exactly once with the selected row and the deck', () => {
	const { adapter, loads } = browse(ROWS, 'r2');
	adapter.loadSelected(2);
	assert.deepEqual(loads, [[ROWS[1], 2]]);
	assert.equal(loads[0][0], ROWS[1], 'the row object itself, not a copy');
});

test('an empty list makes BROWSE and LOAD call nothing and explains why', () => {
	const { adapter, loads } = browse([], null);
	adapter.moveSelection(1);
	adapter.moveSelection(-1);
	adapter.loadSelected(1);
	assert.deepEqual(loads, []);
	assert.equal(adapter.selectedId(), null);
	const reason = adapter.emptyReason();
	assert.equal(typeof reason, 'string');
	assert.ok(reason.trim().length > 0 && /\.$/.test(reason), `a sentence: ${reason}`);
});
