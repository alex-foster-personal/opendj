/**
 * Issue #12955: recoverable track-field save failures keep the draft and expose retry.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadSvelteSsrModule } from './load-svelte-ssr.mjs';

const ENTRY = [
	"export { default as TrackEditor, runTrackEditorSave } from '$lib/track-editing/track-editor.svelte';",
	"export { render } from 'svelte/server';"
].join('\n');

let mod;

before(async () => {
	globalThis.requestAnimationFrame = () => 0;
	globalThis.cancelAnimationFrame = () => {};
	mod = await loadSvelteSsrModule(ENTRY);
});

function renderEditor(props) {
	return mod.render(mod.TrackEditor, { props }).body;
}

function attr(tag, name) {
	const match = tag.match(new RegExp(`\\s${name}="([^"]*)"`));
	return match === null ? null : match[1];
}

function firstInput(html) {
	const match = html.match(/<input[^>]*data-testid="comment-cell-editor"[^>]*>/);
	assert.ok(match, `expected comment editor input in:\n${html}`);
	return match[0];
}

test('[if] save fails recoverably after a field edit [then] the draft stays and an alert names the failure, [else stop].', async () => {
	const html = renderEditor({
		initial: 'before',
		ariaLabel: 'Edit comment',
		testId: 'comment-cell-editor',
		onsave: async () => {
			throw new Error('network');
		},
		oncancel: () => {}
	});
	const input = firstInput(html);
	assert.match(input, /value="before"/);
	const failed = await mod.runTrackEditorSave('after edit', 'before', async () => {
		throw new Error('network down');
	});
	assert.equal(failed.kind, 'failed');
	assert.equal(failed.draft, 'after edit');
	assert.equal(failed.message, 'network down');
	const failedUi = renderEditor({
		initial: 'after edit',
		failurePreview: failed.message,
		ariaLabel: 'Edit comment',
		testId: 'comment-cell-editor',
		onsave: async () => {},
		oncancel: () => {}
	});
	assert.match(failedUi, /data-testid="track-editor-error"/);
	assert.match(failedUi, /role="alert"/);
	assert.match(failedUi, /network down/);
	assert.match(failedUi, /data-testid="track-editor-retry"/);
	assert.match(firstInput(failedUi), /value="after edit"/);
});

test('[if] the user retries the same edit [then] save runs again with the draft kept, [else stop].', async () => {
	let attempts = 0;
	const save = async () => {
		attempts += 1;
		if (attempts === 1) throw new Error('transient');
	};
	const first = await mod.runTrackEditorSave('retry me', 'seed', save);
	assert.equal(first.kind, 'failed');
	assert.equal(first.draft, 'retry me');
	assert.equal(attempts, 1);
	const second = await mod.runTrackEditorSave(first.draft, 'seed', save);
	assert.equal(second.kind, 'saved');
	assert.equal(attempts, 2);
});

test('[if] save succeeds after retry [then] onsuccess runs and no error remains, [else stop].', async () => {
	let attempts = 0;
	let closed = false;
	const html = renderEditor({
		initial: '',
		ariaLabel: 'Edit comment',
		testId: 'comment-cell-editor',
		onsave: async () => {
			attempts += 1;
		},
		oncancel: () => {
			closed = true;
		},
		onsuccess: () => {
			closed = true;
		}
	});
	assert.doesNotMatch(html, /track-editor-error/);
	const saved = await mod.runTrackEditorSave('final', 'old', async () => {
		attempts += 1;
	});
	assert.equal(saved.kind, 'saved');
	assert.equal(attempts, 1);
	assert.equal(closed, false);
});
