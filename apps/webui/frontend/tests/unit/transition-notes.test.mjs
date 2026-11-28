/** PAIR-16831 (issue #15739): transition notes for adjacent playlist rows. */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const { adjacentTransitionNotes } = await loadTypeScriptModule('src/lib/rb/transition-notes.ts');

const ORDER = ['A', 'B', 'C'];

function pairing(overrides) {
	return {
		pairing_id: 'p1',
		from_stable_id: 'A',
		to_stable_id: 'B',
		direction: '->',
		notes: 'drop on the 2',
		updated_at: '2026-11-01T00:00:00Z',
		...overrides
	};
}

function entries(order, pairings) {
	return [...adjacentTransitionNotes(order, pairings).entries()];
}

test('A -> B with a note marks index 1 and nothing at index 2', () => {
	assert.deepEqual(entries(ORDER, [pairing({})]), [
		[1, { note: 'drop on the 2', pairingId: 'p1' }]
	]);
});

test('B -> A does not match the A, B pair', () => {
	assert.deepEqual(entries(ORDER, [pairing({ from_stable_id: 'B', to_stable_id: 'A' })]), []);
});

test('a <-> pairing matches either way', () => {
	const expected = [[1, { note: 'drop on the 2', pairingId: 'p1' }]];
	assert.deepEqual(entries(ORDER, [pairing({ direction: '<->' })]), expected);
	assert.deepEqual(
		entries(ORDER, [pairing({ direction: '<->', from_stable_id: 'B', to_stable_id: 'A' })]),
		expected
	);
});

test('empty, whitespace, null or missing notes make no entry', () => {
	for (const notes of ['', '   \n', null, undefined]) {
		assert.deepEqual(entries(ORDER, [pairing({ notes })]), [], `notes=${JSON.stringify(notes)}`);
	}
});

test('the newest updated_at wins when two pairings match one pair, in either input order', () => {
	const older = pairing({ pairing_id: 'old', notes: 'old note' });
	const newer = pairing({
		pairing_id: 'new',
		notes: 'new note',
		direction: '<->',
		from_stable_id: 'B',
		to_stable_id: 'A',
		updated_at: '2026-11-20T00:00:00Z'
	});
	const expected = [[1, { note: 'new note', pairingId: 'new' }]];
	assert.deepEqual(entries(ORDER, [older, newer]), expected);
	assert.deepEqual(entries(ORDER, [newer, older]), expected);
});

test('consecutive pairs each get their own entry', () => {
	const pairings = [
		pairing({ pairing_id: 'bc', from_stable_id: 'B', to_stable_id: 'C', notes: 'bc' }),
		pairing({ pairing_id: 'ab', notes: 'ab' })
	];
	assert.deepEqual(entries(ORDER, pairings), [
		[1, { note: 'ab', pairingId: 'ab' }],
		[2, { note: 'bc', pairingId: 'bc' }]
	]);
});

test('fewer than two rows give an empty map', () => {
	assert.deepEqual(entries([], [pairing({})]), []);
	assert.deepEqual(entries(['A'], [pairing({})]), []);
});

test('a pairing between non-adjacent rows makes no entry', () => {
	assert.deepEqual(entries(ORDER, [pairing({ to_stable_id: 'C' })]), []);
});

test('a note keeps its original text, surrounding whitespace included', () => {
	assert.deepEqual(entries(ORDER, [pairing({ notes: '  slow fade  ' })]), [
		[1, { note: '  slow fade  ', pairingId: 'p1' }]
	]);
});
