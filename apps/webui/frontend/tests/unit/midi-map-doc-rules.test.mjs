// The daemon's MidiMapDoc binding rules, run in Node by
// `export-midi-maps.mjs --check` over every built-in map (#15552).
//
// Regression lines (single-line format per CLAUDE.md):
//   if two bindings share shift, channel, kind and id without a message naming both then broken
//   if a channel outside 1..16 or a pitchbend id other than 0 passes then broken
//   if a built-in map on main breaks a rule then the export check goes red for every PR

import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadRegistry } from '../../scripts/export-midi-maps.mjs';
import { docProblems } from '../../scripts/midi-map-doc-rules.mjs';

function binding(source, extra = {}) {
	return { source, action: { type: 'deck_play_toggle', deck: 1 }, ...extra };
}

function doc(bindings) {
	return { vendor: 'Test', nameMatch: 'Test', bindings };
}

test('two bindings with the same channel, kind and id name both indexes', () => {
	const problems = docProblems(
		doc([
			binding({ ch: 1, kind: 'note', id: 11 }),
			binding({ ch: 2, kind: 'note', id: 11 }),
			binding({ ch: 1, kind: 'note', id: 11 })
		])
	);
	assert.deepEqual(problems, ['bindings[2]: duplicate source, already bound by bindings[0]']);
	// A shifted twin is a different source to the daemon.
	assert.deepEqual(
		docProblems(
			doc([
				binding({ ch: 1, kind: 'note', id: 11 }),
				binding({ ch: 1, kind: 'note', id: 11 }, { shift: true })
			])
		),
		[]
	);
});

test('a channel of 17 or a pitchbend id of 3 names that binding and field', () => {
	const problems = docProblems(
		doc([binding({ ch: 17, kind: 'cc', id: 4 }), binding({ ch: 1, kind: 'pitchbend', id: 3 })])
	);
	assert.equal(problems.length, 2);
	assert.match(problems[0], /^bindings\[0\]\.source\.ch: channel 17 /);
	assert.match(problems[1], /^bindings\[1\]\.source\.id: pitchbend carries no id byte/);
});

test('every built-in map passes the daemon rules', async () => {
	const { DEVICE_MAP_REGISTRY } = await loadRegistry();
	assert.ok(DEVICE_MAP_REGISTRY.length > 0);
	for (const map of DEVICE_MAP_REGISTRY) {
		assert.deepEqual(docProblems(map), [], `${map.vendor} /${map.nameMatch}/`);
	}
});
