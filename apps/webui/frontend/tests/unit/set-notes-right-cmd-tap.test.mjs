/**
 * SETNOTE-6340b: a lone right-Cmd / right-Ctrl tap toggles the Set notes pad.
 *
 * [if] right Cmd or right Ctrl is pressed and released alone [then] it is a
 * tap; a chord, a left-hand modifier, or a blur in between is not
 */

import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let tap;
let registry;

let deckKey;

before(async () => {
	tap = await loadTypeScriptModule('src/lib/set-notes/hotkey/right-cmd-tap.ts');
	deckKey = await loadTypeScriptModule('src/lib/set-notes/hotkey/deck-key.ts');
	registry = await loadTypeScriptModule('src/lib/components/rb/hotkeys/hotkeys-registry.ts');
});

function press(detector, ...codes) {
	for (const code of codes) detector.keyDown({ code });
	return codes
		.slice()
		.reverse()
		.map((code) => detector.keyUp({ code }));
}

test('the exported codes are the right-hand modifiers', () => {
	assert.equal(tap.RIGHT_CMD_CODE, 'MetaRight');
	assert.equal(tap.RIGHT_CTRL_CODE, 'ControlRight');
	assert.equal(tap.RIGHT_OPT_CODE, 'AltRight');
});

// SETNOTE-17115 (the maintainer, Sat 28 Nov 2026: "toggle on-off with right opt.")
// [if] right Option is tapped alone outside a text field [then] the pad toggles;
// left Option, Option+key and a tap inside an input, textarea or contenteditable
// do not, [else stop].

const INPUT = {
	tagName: 'INPUT',
	type: 'text',
	isContentEditable: false,
	getAttribute: () => null
};
const TEXTAREA = { tagName: 'TEXTAREA', isContentEditable: false, getAttribute: () => null };
const EDITABLE = { tagName: 'DIV', isContentEditable: true, getAttribute: () => null };
const BUTTON = { tagName: 'BUTTON', isContentEditable: false, getAttribute: () => null };

function tapAt(detector, code, target) {
	detector.keyDown({ code, target });
	return detector.keyUp({ code, target });
}

test('SETNOTE-17115: a lone AltRight tap toggles', () => {
	const d = tap.createRightCmdTapDetector();
	assert.deepEqual(press(d, 'AltRight'), [true]);
	assert.equal(tapAt(d, 'AltRight', BUTTON), true, 'a focused button is not text entry');
});

test('SETNOTE-17115: AltLeft never toggles', () => {
	const d = tap.createRightCmdTapDetector();
	assert.deepEqual(press(d, 'AltLeft'), [false]);
});

test('SETNOTE-17115: Option used as a modifier never toggles', () => {
	const d = tap.createRightCmdTapDetector();
	assert.deepEqual(press(d, 'AltRight', 'KeyE'), [false, false], 'Opt+E');
	assert.deepEqual(press(d, 'AltLeft', 'AltRight'), [false, false], 'left+right Option');
	assert.deepEqual(
		press(d, 'ShiftLeft', 'AltRight'),
		[false, false],
		'Shift+Right Opt is the large library'
	);
	assert.deepEqual(press(d, 'AltRight', 'MetaRight'), [false, false]);
	assert.deepEqual(press(d, 'AltRight'), [true], 'a lone tap recovers after each chord');
});

test('SETNOTE-17115: AltRight typed in an input, textarea or contenteditable never toggles', () => {
	for (const [name, target] of [
		['input', INPUT],
		['textarea', TEXTAREA],
		['contenteditable', EDITABLE]
	]) {
		const d = tap.createRightCmdTapDetector();
		assert.equal(tapAt(d, 'AltRight', target), false, name);
		assert.equal(tapAt(d, 'AltRight', null), true, `${name}: a tap outside the field still works`);
	}
});

test('SETNOTE-17115 control: the right Cmd tap still toggles from inside a text field', () => {
	const d = tap.createRightCmdTapDetector();
	assert.equal(tapAt(d, 'MetaRight', EDITABLE), true, 'the pad is dismissed from its own editor');
	assert.equal(tapAt(d, 'ControlRight', INPUT), true);
});

test('a MetaRight tap fires', () => {
	const d = tap.createRightCmdTapDetector();
	assert.deepEqual(press(d, 'MetaRight'), [true]);
});

test('a ControlRight tap fires', () => {
	const d = tap.createRightCmdTapDetector();
	assert.deepEqual(press(d, 'ControlRight'), [true]);
});

test('MetaRight+KeyC is a chord, not a tap', () => {
	const d = tap.createRightCmdTapDetector();
	assert.deepEqual(press(d, 'MetaRight', 'KeyC'), [false, false]);
});

test('macOS dropping the KeyC keyup under Cmd does not stick the next tap', () => {
	const d = tap.createRightCmdTapDetector();
	d.keyDown({ code: 'MetaRight' });
	d.keyDown({ code: 'KeyC' });
	assert.equal(d.keyUp({ code: 'MetaRight' }), false);
	assert.deepEqual(press(d, 'MetaRight'), [true]);
});

test('left-hand modifiers never arm', () => {
	const d = tap.createRightCmdTapDetector();
	assert.deepEqual(press(d, 'MetaLeft'), [false]);
	assert.deepEqual(press(d, 'ControlLeft'), [false]);
});

test('right Cmd pressed while another key is held does not arm', () => {
	const d = tap.createRightCmdTapDetector();
	d.keyDown({ code: 'ShiftLeft' });
	d.keyDown({ code: 'MetaRight' });
	assert.equal(d.keyUp({ code: 'MetaRight' }), false);
});

for (const left of ['MetaLeft', 'ControlLeft']) {
	for (const right of ['MetaRight', 'ControlRight']) {
		for (const leftFirstDown of [true, false]) {
			for (const leftFirstUp of [true, false]) {
				test(`SETNOTE-9940: ${left}+${right}, left down first=${leftFirstDown}, left up first=${leftFirstUp}`, () => {
					const d = tap.createRightCmdTapDetector();
					for (const code of leftFirstDown ? [left, right] : [right, left]) {
						d.keyDown({ code });
					}
					for (const code of leftFirstUp ? [left, right] : [right, left]) {
						assert.equal(d.keyUp({ code }), false, 'a modifier pair never toggles');
					}
					assert.deepEqual(press(d, right), [true], 'a subsequent lone tap recovers');
				});
			}
		}
	}
}

test('SETNOTE-9940: holding left Cmd and tapping right Cmd never toggles', () => {
	const d = tap.createRightCmdTapDetector();
	d.keyDown({ code: 'MetaLeft' });
	d.keyDown({ code: 'MetaRight' });
	assert.equal(d.keyUp({ code: 'MetaRight' }), false);
});

test('any chord with a right modifier never completes a tap', () => {
	const d = tap.createRightCmdTapDetector();
	assert.deepEqual(press(d, 'MetaLeft', 'MetaRight', 'KeyC'), [false, false, false]);
	assert.deepEqual(press(d, 'ControlLeft', 'MetaRight'), [false, false]);
	assert.deepEqual(press(d, 'MetaRight', 'ControlRight'), [false, false]);
});

test('a lone tap still fires after a rejected chord', () => {
	const d = tap.createRightCmdTapDetector();
	press(d, 'MetaLeft', 'MetaRight');
	assert.deepEqual(press(d, 'MetaRight'), [true]);
	press(d, 'ControlLeft', 'ControlRight');
	assert.deepEqual(press(d, 'ControlRight'), [true]);
});

test('a blur between keydown and keyup disarms', () => {
	const d = tap.createRightCmdTapDetector();
	d.keyDown({ code: 'MetaRight' });
	d.blur();
	assert.equal(d.keyUp({ code: 'MetaRight' }), false);
});

test('auto-repeat keydowns of the held modifier keep it armed', () => {
	const d = tap.createRightCmdTapDetector();
	d.keyDown({ code: 'MetaRight' });
	d.keyDown({ code: 'MetaRight', repeat: true });
	assert.equal(d.keyUp({ code: 'MetaRight' }), true);
});

test('the hotkeys cheatsheet lists the Set notes tap', () => {
	const row = registry.HOTKEY_REGISTRY.find((entry) => entry.id === 'set-notes-toggle');
	assert.ok(row, 'set-notes-toggle must be in HOTKEY_REGISTRY');
	assert.equal(row.chord, registry.SET_NOTES_TAP_CHORD);
	assert.match(row.chord, /Right Cmd/);
	assert.match(row.chord, /Right Opt/, 'SETNOTE-17115');
	const library = registry.HOTKEY_REGISTRY.find((entry) => entry.id === 'large-library');
	assert.equal(library.chord, 'Shift+Right Opt', 'the large library moved off the lone tap');
});

const PLAIN = { repeat: false, metaKey: false, ctrlKey: false, altKey: false, shiftKey: false };

test('SETNOTE-9940: an unmodified digit counts as a deck key', () => {
	assert.equal(deckKey.isPlainDeckKey(PLAIN), true);
});

test('SETNOTE-9940: Shift is a modifier, so Shift+digit stays ordinary input', () => {
	assert.equal(deckKey.isPlainDeckKey({ ...PLAIN, shiftKey: true }), false);
});

test('Cmd, Ctrl, Alt and repeat each keep the digit ordinary input', () => {
	for (const field of ['metaKey', 'ctrlKey', 'altKey', 'repeat']) {
		assert.equal(deckKey.isPlainDeckKey({ ...PLAIN, [field]: true }), false, field);
	}
});
