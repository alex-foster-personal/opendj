// requirement: PARITY-13833
// [if] Shift+right Option does not toggle the large library, or a lone right Option (the Set notes tap, SETNOTE-17115), left Option or typing triggers it [then] the library hotkey misfires, [else stop].
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';

import { loadTypeScriptModule } from './load-typescript.mjs';

const H = await loadTypeScriptModule('src/lib/rb/large-library-hotkey.ts');
const ev = (over = {}) => ({
	code: 'AltRight',
	metaKey: false,
	ctrlKey: false,
	shiftKey: true,
	target: null,
	...over
});

test('Shift+AltRight toggles; a lone AltRight, AltLeft and other chords do not', () => {
	assert.equal(H.isLargeLibraryHotkey(ev()), true);
	assert.equal(
		H.isLargeLibraryHotkey(ev({ shiftKey: false })),
		false,
		'a lone right Option is the Set notes tap (SETNOTE-17115)'
	);
	assert.equal(H.isLargeLibraryHotkey(ev({ code: 'AltLeft' })), false);
	assert.equal(H.isLargeLibraryHotkey(ev({ metaKey: true })), false);
	assert.equal(H.isLargeLibraryHotkey(ev({ repeat: true })), false);
});

test('Shift+AltRight inside an input does nothing', () => {
	const input = {
		tagName: 'INPUT',
		type: 'text',
		isContentEditable: false,
		closest: () => null,
		getAttribute: () => null
	};
	assert.equal(H.isLargeLibraryHotkey(ev({ target: input })), false);
});

test('the technically-working Opt reveal ignores AltRight', () => {
	const src = readFileSync(
		new URL('../../src/lib/rb/technically-working-hotkeys.ts', import.meta.url),
		'utf8'
	);
	assert.match(src, /e\.key === 'Alt' && e\.code !== 'AltRight'/);
});
