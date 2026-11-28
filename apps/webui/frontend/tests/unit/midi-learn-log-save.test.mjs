// Acceptance: a selected device's retained learn-log rows save through the
// shared observed-wires converter, and Save capture is disabled without a
// selected device or matching rows.
// Acceptance: the log-device select contains distinct first-seen deviceName
// values and passes the selected value to MidiLearnLogRows for row filtering.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const FRONTEND_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const SOURCE_PATH = resolve(FRONTEND_ROOT, 'src/lib/components/rb/midi/MidiLearnLog.svelte');

function sourceWithoutComments() {
	return readFileSync(SOURCE_PATH, 'utf8')
		.replace(/<!--[\s\S]*?-->/g, '')
		.replace(/\/\*[\s\S]*?\*\//g, '')
		.replace(/^\s*\/\/.*$/gm, '');
}

test('learn-log save wiring filters devices and downloads observed wires', () => {
	const source = sourceWithoutComments();
	assert.ok(
		source.includes(
			"import { captureFileName, toObservedWires } from '$lib/components/rb/midi/midi-learn-capture';"
		),
		'capture helpers are imported from the shared converter'
	);
	assert.match(
		source,
		/const devices = \$derived\(Array\.from\(new Set\(learnLog\.map\(\(entry\) => entry\.deviceName\)\)\)\);/
	);
	assert.match(source, /<select bind:value=\{selectedDevice\} aria-label="Log device">/);
	assert.match(source, /\{#each devices as device\}/);
	assert.match(source, /device=\{selectedDevice \|\| null\}/);

	const saveBody = source.match(/function saveCapture\(\): void \{([\s\S]*?)\n\t\}/)?.[1];
	assert.ok(saveBody, 'saveCapture body is present');
	assert.match(saveBody, /if \(selectedDevice === '' \|\| filteredLog\.length === 0\) return;/);
	assert.match(saveBody, /toObservedWires\(filteredLog, \{/);
	assert.match(saveBody, /epochAtPerfZeroMs: performance\.timeOrigin/);
	assert.match(saveBody, /captureFileName\(selectedDevice, new Date\(\)\.toISOString\(\)\)/);
	assert.match(
		saveBody,
		/new Blob\(\[JSON\.stringify\(capture, null, 2\)\], \{ type: 'application\/json' \}\)/
	);
	assert.match(saveBody, /anchor\.download = captureFileName/);
	assert.match(saveBody, /window\.setTimeout\(\(\) => URL\.revokeObjectURL\(url\), 0\)/);

	assert.match(
		source,
		/<button[\s\S]*?disabled=\{!selectedDevice \|\| filteredLog\.length === 0\}[\s\S]*?onclick=\{saveCapture\}>Save capture/
	);
});
