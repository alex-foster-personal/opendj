/**
 * The comment hotkey, and the one shortcut allowed inside a text field.
 *
 * Issue #3528: global shortcuts use the shared text-entry predicate, not the
 * old native-interactive guard.
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';
import { before } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

function read(rel) {
	return readFileSync(fileURLToPath(new URL(`../../${rel}`, import.meta.url)), 'utf8');
}

const hotkeys = read('src/lib/rb/performance-hotkeys.ts');
// the m hotkey moved into its own module (comment-pin-hotkeys.ts), installed
// from +layout.svelte, so it fires globally rather than only while the
// performance-hotkeys handler is attached.
const commentPinHotkeys = read('src/lib/rb/comment-pin-hotkeys.ts');
const routing = read('src/lib/rb/performance-shortcut-routing.ts');
// #4000 (issue #3980) moved the key check out of the installer into the pure
// router, which comment-pin-hotkey-routing.test.mjs exercises behaviorally.
const commentPinRouting = read('src/lib/rb/comment-pin-hotkey-routing.ts');
// savePinDraft's textarea moved into its own component (Thu 3 Sep 2026,
// pin review v2) to bring FeedbackWidget.svelte back under the 600-line
// file-size gate.
const draftBubble = read('src/lib/components/rb/FeedbackPinDraftBubble.svelte');

let commentPin;
before(async () => {
	commentPin = await loadTypeScriptModule('src/lib/rb/comment-pin-hotkey-routing.ts');
});

test("'m' arms comment pin placement", () => {
	assert.match(commentPinRouting, /e\.key !== 'm' && e\.key !== 'M'/);
	assert.match(commentPinHotkeys, /resolveCommentPinHotkey\(e\)/);
	assert.match(commentPinHotkeys, /armPinPlacement\(\)/);
	assert.match(commentPinHotkeys, /resolveCommentPinHotkey/);
	assert.match(hotkeys, /armPinPlacement/);
	assert.match(routing, /kind: 'm'/);
});

test('no shortcut fires while a text field has focus, or with a modifier held', () => {
	assert.match(routing, /if \(isTextEntryTarget\(e\.target\)\) return null;/);
	assert.match(routing, /if \(isTextEntryTarget\(e\.target\) \|\| e\.metaKey \|\| e\.ctrlKey \|\| e\.altKey\) return null;/);
	assert.match(commentPinRouting, /isTextEntryTarget\(e\.target\)/);
	assert.doesNotMatch(commentPinHotkeys, /isNativeInteractiveTarget/);
	assert.doesNotMatch(commentPinRouting, /isNativeInteractiveTarget/);
	assert.doesNotMatch(hotkeys, /isNativeInteractiveTarget/);
});

test('focused select keeps native type-ahead from the comment-pin listener', () => {
	const select = { tagName: 'SELECT' };
	assert.equal(
		commentPin.resolveCommentPinHotkey({
			key: 'm',
			target: select,
			metaKey: false,
			ctrlKey: false,
			altKey: false,
			shiftKey: false
		}),
		null
	);
});

test('Cmd/Ctrl+Enter saves the comment being typed', () => {
	const at = draftBubble.indexOf('class="fb-bubble-text"');
	assert.ok(at > 0, 'the comment textarea moved');
	const tag = draftBubble.slice(at, draftBubble.indexOf('></textarea>', at));
	assert.match(tag, /e\.key === 'Enter' && \(e\.metaKey \|\| e\.ctrlKey\)/);
	assert.match(tag, /savePinDraft\(\)/);
});
