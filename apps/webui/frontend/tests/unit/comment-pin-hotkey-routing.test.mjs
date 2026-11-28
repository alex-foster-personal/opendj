/**
 * Issue #3980: shared M / Cmd+Shift+M routing for comment pins.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let routing;

class FakeElement {}
class FakeHTMLElement extends FakeElement {}

function target(tagName, overrides = {}) {
	const el = new FakeHTMLElement();
	el.tagName = tagName;
	el.type = overrides.type ?? null;
	el.isContentEditable = overrides.contentEditable ?? false;
	el.getAttribute = (name) => (name === 'role' ? (overrides.role ?? null) : null);
	el.hasAttribute = (name) =>
		name === 'data-hotkey-pointer-only' ? overrides.pointerOnly === true : false;
	return el;
}

function key(overrides = {}) {
	return {
		key: overrides.key ?? 'm',
		target: overrides.target ?? target('BODY'),
		metaKey: overrides.metaKey ?? false,
		ctrlKey: overrides.ctrlKey ?? false,
		altKey: overrides.altKey ?? false,
		shiftKey: overrides.shiftKey ?? false
	};
}

before(async () => {
	globalThis.Element = FakeElement;
	globalThis.HTMLElement = FakeHTMLElement;
	routing = await loadTypeScriptModule('src/lib/rb/comment-pin-hotkey-routing.ts');
});

test('plain m arms on button and library row', () => {
	for (const focus of [target('BUTTON'), target('TR', { role: 'row' })]) {
		assert.equal(routing.resolveCommentPinHotkey(key({ target: focus })), 'arm');
	}
});

test('plain m does not arm in text input', () => {
	assert.equal(
		routing.resolveCommentPinHotkey(key({ target: target('INPUT', { type: 'text' }) })),
		null
	);
});

test('plain m arms on pointer-only canvas attribute', () => {
	assert.equal(
		routing.resolveCommentPinHotkey(key({ target: target('CANVAS', { pointerOnly: true }) })),
		'arm'
	);
});

test('FB-19: Cmd+Shift+M arms even in textarea', () => {
	assert.equal(
		routing.resolveCommentPinHotkey(
			key({
				target: target('TEXTAREA'),
				metaKey: true,
				shiftKey: true
			})
		),
		'arm'
	);
});

// pin 28a5effd: a Settings-overlay veto left a dead area for the comment
// hotkey. A focused select deliberately remains outside that policy: its
// native type-ahead owns plain letters.
//
// - if the Settings overlay vetoes m then no pin can be placed on Settings,
//   which is exactly where most of the dropdowns live -> broken
// - if a focused <select> does not own m then its native type-ahead is broken
// - if m arms while typing in a text input, textarea or contenteditable then
//   the letter is stolen from the text -> broken (the overshoot)
test('focused select keeps native type-ahead from the comment-pin listener', () => {
	assert.equal(routing.resolveCommentPinHotkey(key({ target: target('SELECT') })), null);
	assert.equal(routing.resolveCommentPinHotkey(key({ key: 'M', target: target('SELECT') })), null);
});

test('pin 28a5effd: the router takes no Settings veto', () => {
	assert.equal(
		routing.resolveCommentPinHotkey.length,
		1,
		'the router must take the key event only: a second options argument is how the veto got in'
	);
});

test('pin 28a5effd: plain m still never arms while typing', () => {
	const typing = [
		target('INPUT', { type: 'text' }),
		target('INPUT', { type: 'search' }),
		target('INPUT', { type: 'number' }),
		target('INPUT', { type: '' }),
		target('TEXTAREA'),
		target('DIV', { contentEditable: true }),
		target('DIV', { role: 'textbox' }),
		target('INPUT', { role: 'combobox', type: 'text' })
	];
	for (const focus of typing) {
		assert.equal(routing.resolveCommentPinHotkey(key({ target: focus })), null);
	}
});

test('pin 28a5effd: the installer does not consult the Settings overlay', async () => {
	const { readFileSync } = await import('node:fs');
	const src = readFileSync(
		new URL('../../src/lib/rb/comment-pin-hotkeys.ts', import.meta.url),
		'utf8'
	);
	assert.doesNotMatch(src, /isSettingsOpen/);
});

test('issue #11518: trigger and panel descendants own plain M but allow backup chords', () => {
	for (const focus of [target('INPUT', { type: 'checkbox' }), target('BUTTON'), target('SPAN')]) {
		focus.closest = (selector) => (selector === '[data-owns-letter-keys]' ? {} : null);
		for (const letter of ['m', 'M']) {
			assert.equal(routing.resolveCommentPinHotkey(key({ key: letter, target: focus })), null);
		}
		for (const modifier of ['metaKey', 'ctrlKey']) {
			assert.equal(routing.resolveCommentPinHotkey(key({ target: focus, [modifier]: true, shiftKey: true })), 'arm');
		}
	}
	const outside = target('BUTTON');
	outside.closest = () => null;
	assert.equal(routing.resolveCommentPinHotkey(key({ target: outside })), 'arm');
});

test('both compatible dropdown surfaces carry the letter-key owner marker', async () => {
	const { readFileSync } = await import('node:fs');
	for (const file of ['CompatibleFilterPopover.svelte', 'CompatibleFilterPanel.svelte']) {
		const src = readFileSync(new URL(`../../src/lib/components/rb/browser/${file}`, import.meta.url), 'utf8');
		assert.match(src, /data-owns-letter-keys=""/, file);
	}
});
