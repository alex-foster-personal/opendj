/**
 * #12266: selector shortcut bindings use the same A11Y-02 suppression contract as
 * performance hotkeys (private-path-redacted Goal + A11Y-02).
 *
 * Regression lines:
 * - if a selector shortcut is pressed from a text entry target then broken
 * - if a selector shortcut is pressed from a native button then broken
 * - if a selector shortcut is pressed from inert page chrome then broken
 */
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

class FakeElement {}
class FakeHTMLElement extends FakeElement {}

function element(tagName, { type = 'text', role = null, tabindex = false } = {}) {
	const target = new FakeHTMLElement();
	target.tagName = tagName;
	target.type = type;
	target.isContentEditable = false;
	target.getAttribute = (name) => (name === 'role' ? role : name === 'tabindex' ? tabindex : null);
	target.hasAttribute = (name) => name === 'tabindex' && tabindex !== false;
	return target;
}

const PAGE = element('DIV');
const TEXT = element('INPUT', { type: 'text' });
const BUTTON = element('BUTTON');

const SELECTOR_KEYS = ['w', 'a', 's', 'd', 'e', 'q'];

let routing;

before(async () => {
	globalThis.Element = FakeElement;
	globalThis.HTMLElement = FakeHTMLElement;
	routing = await loadTypeScriptModule('src/lib/rb/performance-shortcut-routing.ts');
});

function bareKey(key, target = PAGE) {
	return {
		code: '',
		key,
		target,
		metaKey: false,
		ctrlKey: false,
		altKey: false,
		shiftKey: false,
		repeat: false
	};
}

// [if] a selector shortcut is pressed from a text entry target [then] it is not routed, [else stop].
test('A11Y-02: selector shortcuts are suppressed from a text entry target', () => {
	for (const key of SELECTOR_KEYS) {
		assert.equal(
			routing.resolvePerformanceShortcutAction(bareKey(key, TEXT)),
			null,
			`${key} from INPUT`
		);
	}
});

// [if] a selector shortcut is pressed from a native button [then] it is not routed, [else stop].
test('A11Y-02: selector shortcuts are suppressed from a native button', () => {
	for (const key of SELECTOR_KEYS) {
		assert.equal(
			routing.resolvePerformanceShortcutAction(bareKey(key, BUTTON)),
			null,
			`${key} from BUTTON`
		);
	}
});

// [if] a selector shortcut is pressed from inert page chrome [then] it routes to the selector, [else stop].
test('A11Y-02: selector shortcuts route from inert page chrome', () => {
	assert.deepEqual(routing.resolvePerformanceShortcutAction(bareKey('d')), {
		kind: 'selector',
		command: 'selector.move.right',
		repeat: false
	});
	assert.deepEqual(routing.resolvePerformanceShortcutAction(bareKey('e')), {
		kind: 'selector',
		command: 'selector.drill-in',
		repeat: false
	});
});

test('selector routing pins both shared A11Y-02 predicates on selectorAction', async () => {
	const source = await readFile('src/lib/rb/performance-shortcut-routing.ts', 'utf8');
	const start = source.indexOf('function selectorAction');
	assert.ok(start >= 0, 'selectorAction must exist');
	const body = source.slice(start, start + 600);
	assert.match(body, /isTextEntryTarget\(e\.target\)/);
	// _isFocusedNativeControl is isNativeInteractiveTarget behind a no-DOM guard.
	assert.match(body, /_isFocusedNativeControl\(e\.target\)/);
});
