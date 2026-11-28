// [if] a document has bindings on channels 2, 1, 1 [then] editorRows lists channel 1 first with friendlyLabel labels and tier chips, and filterRows 'ch 2' keeps only channel 2, [else stop]
// [if] deleteBinding(doc, 1) runs [then] the result keeps the id with one fewer binding and the input is unchanged, [else stop]
// [if] copyBuiltin is given a built-in map [then] every binding carries hand provenance naming the vendor, [else stop]
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let editor;
let format;

before(async () => {
	editor = await loadTypeScriptModule('src/lib/components/rb/midi/midi-map-editor.ts');
	format = await loadTypeScriptModule('src/lib/components/rb/midi/midi-format.ts');
});

function fixtureDoc() {
	return {
		schemaVersion: 1,
		id: 'pioneer-ddj-400-mine',
		vendor: 'Pioneer',
		model: 'DDJ-400',
		nameMatch: 'DDJ-400',
		bindings: [
			{
				source: { ch: 2, kind: 'note', id: 11 },
				action: { type: 'deck_play_toggle', deck: 2 },
				provenance: { tier: 'vendor-pdf', cite: 'DDJ-400 MIDI list p.3', verified: true }
			},
			{
				source: { ch: 1, kind: 'note', id: 12 },
				action: { type: 'deck_cue', deck: 1 },
				shift: true,
				provenance: { tier: 'learned', cite: 'learned', verified: false }
			},
			{
				source: { ch: 1, kind: 'note', id: 11 },
				action: { type: 'deck_play_toggle', deck: 1 },
				provenance: { tier: 'mixxx', cite: 'mixxx DDJ-400 script', verified: true }
			}
		]
	};
}

test('rows sort channel 1 first with friendly labels and tier chips, and filter by source text', () => {
	const doc = fixtureDoc();
	const rows = editor.editorRows(doc);
	assert.deepEqual(
		rows.map((row) => [row.index, row.source]),
		[
			[2, 'ch 1 note 11'],
			[1, 'ch 1 note 12'],
			[0, 'ch 2 note 11']
		]
	);
	for (const row of rows) {
		assert.equal(row.label, format.friendlyLabel(doc.bindings[row.index].action));
		assert.equal(row.chip.tier, doc.bindings[row.index].provenance.tier);
		assert.match(row.chip.text, new RegExp(row.chip.tier));
	}
	assert.equal(rows[1].shift, true);
	assert.equal(rows[1].chip.text, 'learned unverified');
	assert.deepEqual(
		editor.filterRows(rows, 'ch 2').map((row) => row.index),
		[0]
	);
});

test('deleteBinding returns a new doc with the same id and one fewer binding', () => {
	const doc = fixtureDoc();
	const before = JSON.stringify(doc);
	const after = editor.deleteBinding(doc, 1);
	assert.equal(after.id, doc.id);
	assert.equal(after.bindings.length, 2);
	assert.deepEqual(after.bindings, [doc.bindings[0], doc.bindings[2]]);
	assert.equal(JSON.stringify(doc), before, 'the input doc must not change');
	assert.throws(() => editor.deleteBinding(doc, 3), RangeError);
});

test('copyBuiltin marks every binding as hand-copied from the named vendor', () => {
	const builtin = {
		vendor: 'Pioneer',
		nameMatch: 'DDJ-FLX4',
		bindings: [
			{ source: { ch: 1, kind: 'note', id: 11 }, action: { type: 'deck_play_toggle', deck: 1 } },
			{ source: { ch: 2, kind: 'note', id: 12 }, action: { type: 'deck_cue', deck: 2 } }
		]
	};
	const doc = editor.copyBuiltin(builtin, { id: 'pioneer-ddj-flx4-copy', model: 'DDJ-FLX4' });
	assert.equal(doc.id, 'pioneer-ddj-flx4-copy');
	assert.equal(doc.bindings.length, 2);
	for (const binding of doc.bindings) {
		assert.deepEqual(binding.provenance, {
			tier: 'hand',
			cite: 'copied from built-in Pioneer map',
			verified: true
		});
	}
	assert.equal('provenance' in builtin.bindings[0], false, 'the built-in map must not change');
});
