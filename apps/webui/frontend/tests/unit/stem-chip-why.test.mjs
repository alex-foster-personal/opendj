// requirement: A11Y-17255
/**
 * Why a deck's stem chips are inert on a track with no stems (src/lib/rb/stem-chip-why.ts).
 *
 * Regression lines:
 * - [if] a no-stems chip does not name SEPARATE when it can be pressed [then] a person or an
 *   agent pressing "VOCAL stem mute deck 1" is left guessing, [else stop].
 * - [if] a ready, loading, failed or switched-off row says "No stems yet" [then] the text lies, [else stop].
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let why;
let sep;

before(async () => {
	why = await loadTypeScriptModule('src/lib/rb/stem-chip-why.ts');
	sep = await loadTypeScriptModule('src/lib/rb/stem-separate-view.ts');
});

const BASE = {
	refusal: null,
	checking: false,
	job: null,
	enqueueError: null,
	starting: false,
	probed: true
};

test('no stems and SEPARATE can be pressed: "No stems yet: press SEPARATE"', () => {
	assert.equal(
		why.noStemsChipWhy('none', sep.separateActionView(BASE)),
		'No stems yet: press SEPARATE'
	);
});

test('a separation already running: the chips say so', () => {
	const view = sep.separateActionView({
		...BASE,
		job: { id: 'j1', status: 'running', scope: 'track', confirmed: true }
	});
	assert.equal(view.disabled, true);
	assert.match(
		why.noStemsChipWhy('none', view),
		/^No stems yet: (separating|queued) now; the stem buttons work when it finishes$/
	);
});

test('separation refused here: the chips carry the reason', () => {
	const view = sep.separateActionView({
		...BASE,
		refusal: 'this build has no GPU relay and no local separator'
	});
	assert.equal(why.noStemsChipWhy('none', view), `No stems yet. ${view.tip}`);
	assert.match(view.tip, /no GPU relay/);
});

test('mixer strip (no separate button): point at the deck', () => {
	assert.equal(why.noStemsChipWhy('none', null), 'No stems yet: press SEPARATE on the deck');
});

test('any other stem state: nothing', () => {
	for (const status of [
		'ready',
		'probing',
		'fetching',
		'downloading',
		'decoding',
		'waiting',
		'switching',
		'error',
		'off',
		'empty'
	]) {
		assert.equal(why.noStemsChipWhy(status, sep.separateActionView(BASE)), null, status);
	}
});
