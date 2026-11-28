/**
 * #15790: the open Cmd-K command bar owns every key typed on its own controls (filter chips,
 * deck picker rows), so the /performance router resolves nothing for a target inside it.
 *
 * Regression lines:
 * - if a C, V, K, P, WASD letter, arrow, digit or Space typed on a command bar button resolves then broken
 * - if the same keys on a deck element outside the bar stop routing as before then broken
 * - if Cmd+K inside the bar resolves differently from Cmd+K on the page then broken
 * - if a key inside the bar calls a handler or preventDefault then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

class FakeElement {}
class FakeHTMLElement extends FakeElement {}

let routing;

before(async () => {
	globalThis.Element = FakeElement;
	globalThis.HTMLElement = FakeHTMLElement;
	routing = await loadTypeScriptModule('src/lib/rb/performance-shortcut-routing.ts');
});

const COMMAND_BAR = {
	tagName: 'DIV',
	getAttribute: (name) => (name === 'data-testid' ? 'command-bar' : null)
};

/** A button in the bar; closest() matches only the bar, never the popup selector. */
function barButton() {
	const target = new FakeHTMLElement();
	target.tagName = 'BUTTON';
	target.type = 'button';
	target.isContentEditable = false;
	target.getAttribute = () => null;
	target.hasAttribute = () => false;
	target.closest = (selector) =>
		selector.includes('data-testid="command-bar"') ? COMMAND_BAR : null;
	return target;
}

const DECK = { tagName: 'DIV', getAttribute: () => null, closest: () => null };
const PAGE = { tagName: 'DIV', getAttribute: () => null };

function key(k, target, extra = {}) {
	return {
		code: k === ' ' ? 'Space' : /^[0-9]$/.test(k) ? `Digit${k}` : '',
		key: k,
		target,
		metaKey: false,
		ctrlKey: false,
		altKey: false,
		shiftKey: false,
		repeat: false,
		...extra
	};
}

const KEYS = [
	'c',
	'v',
	'k',
	'p',
	'w',
	'a',
	's',
	'd',
	'ArrowUp',
	'ArrowDown',
	'ArrowLeft',
	'ArrowRight',
	'1',
	' ',
	'm',
	'Escape'
];
const RICH_CONTEXT = {
	gridJump: true,
	deckFocus: true,
	selectorLeafId: 'x',
	selectorLeafAdjustable: () => true
};

test('if a C, V, K, P, WASD letter, arrow, digit or Space typed on a command bar button resolves then broken', () => {
	for (const k of KEYS) {
		assert.equal(
			routing.resolvePerformanceShortcutAction(key(k, barButton()), {}),
			null,
			`${k} (empty context)`
		);
		assert.equal(
			routing.resolvePerformanceShortcutAction(key(k, barButton()), RICH_CONTEXT),
			null,
			`${k} (selector leaf + grid jump)`
		);
	}
});

test('if the same keys on a deck element outside the bar stop routing as before then broken', () => {
	for (const k of KEYS) {
		for (const context of [{}, RICH_CONTEXT]) {
			assert.deepEqual(
				routing.resolvePerformanceShortcutAction(key(k, DECK), context),
				routing.resolvePerformanceShortcutAction(key(k, PAGE), context),
				k
			);
		}
	}
	assert.deepEqual(routing.resolvePerformanceShortcutAction(key('c', DECK), {}), {
		kind: 'recent-deck',
		verb: 'cue',
		repeat: false
	});
	assert.deepEqual(routing.resolvePerformanceShortcutAction(key('v', DECK), {}), {
		kind: 'recent-deck',
		verb: 'beat-sync',
		repeat: false
	});
	assert.notEqual(routing.resolvePerformanceShortcutAction(key('k', DECK), {}), null);
});

test('if Cmd+K inside the bar resolves differently from Cmd+K on the page then broken', () => {
	for (const mod of [{ metaKey: true }, { ctrlKey: true }]) {
		assert.deepEqual(
			routing.resolvePerformanceShortcutAction(key('k', barButton(), mod), {}),
			routing.resolvePerformanceShortcutAction(key('k', PAGE, mod), {})
		);
	}
});

test('if a key inside the bar calls a handler or preventDefault then broken', () => {
	const calls = [];
	const handlers = new Proxy(
		{},
		{
			get: (_target, name) => () => {
				calls.push(String(name));
			}
		}
	);
	const event = {
		...key('c', barButton()),
		timeStamp: 0,
		preventDefault: () => calls.push('preventDefault')
	};
	assert.equal(routing.handlePerformanceShortcutKeydown(event, handlers, {}), false);
	assert.deepEqual(calls, []);
});
