// [if] a canonical chord is formatted for a platform [then] macOS reads the
// Command symbol, every other platform reads Ctrl, and the accessible name is
// words only, so a screen reader cannot misread a symbol or a "+"
//
// Regression lines:
// - if Cmd is shown as Ctrl on a Mac then the label names a key the user
//   does not press
// - if the accessible name keeps the symbol then a screen reader says
//   "place of interest sign K" instead of "Command K"

import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/keyboard/chord-display.ts');
});

test('Cmd+K on macOS reads the Command symbol and says Command K', () => {
	assert.deepEqual(mod.formatChord('Cmd+K', 'MacIntel'), {
		label: '⌘K',
		accessibleName: 'Command K'
	});
});

test('Cmd+K on Windows reads Ctrl+K and says Control K', () => {
	assert.deepEqual(mod.formatChord('Cmd+K', 'Win32'), {
		label: 'Ctrl+K',
		accessibleName: 'Control K'
	});
});

test('Cmd+Shift+Comma on Linux reads Ctrl+Shift+, and says Control Shift Comma', () => {
	assert.deepEqual(mod.formatChord('Cmd+Shift+Comma', 'Linux x86_64'), {
		label: 'Ctrl+Shift+,',
		accessibleName: 'Control Shift Comma'
	});
});
