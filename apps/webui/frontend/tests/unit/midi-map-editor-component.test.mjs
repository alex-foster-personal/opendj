// [if] a mapped MIDI device is listed [then] an installed map offers Edit map
// and a built-in one offers Copy to installed map, and the editor saves its
// deletes and copies with PUT /api/v1/midi/maps/{id} (#10080)
//
// Regression lines:
// - if Delete edits the doc in place or PUTs another body then the saved map
//   and the table disagree
// - if a built-in map shows Edit map then a save would overwrite nothing the
//   user owns and the shipped map stays in force
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';

const read = (name) =>
	readFileSync(new URL(`../../src/lib/components/rb/midi/${name}`, import.meta.url), 'utf8');
const editor = read('MidiMapEditor.svelte');
const list = read('MidiDeviceList.svelte');

test('Delete PUTs deleteBinding to the encoded map url and the copy action PUTs copyBuiltin', () => {
	assert.match(editor, /`\$\{RB_API_BASE\}\/api\/v1\/midi\/maps\/\$\{encodeURIComponent\(id\)\}`/);
	assert.match(editor, /method: 'PUT'[\s\S]{0,160}body: JSON\.stringify\(next\)/);
	assert.match(editor, /void _save\(deleteBinding\(doc, index\)\)/);
	assert.match(
		editor,
		/copyBuiltin\(builtin, \{ id: guidedSetupMapId\(deviceName\), model: deviceName \}\)/
	);
	assert.match(
		editor,
		/function copyToInstalled\(\): void \{\s*if \(draft !== null\) void _save\(draft\);/
	);
});

test('Edit map shows only for an installed map, Copy to installed map only for a mapped device without one', () => {
	assert.match(
		list,
		/\{#if _installedId\(device\.id\) !== null\}\s*<button[^\n]*>Edit map<\/button>\s*\{:else if device\.mapVendor !== null\}\s*<button[^\n]*>Copy to installed map<\/button>\s*\{\/if\}/
	);
	assert.match(list, /return map === null \? null : installedMapIdFor\(map\.nameMatch\);/);
});
