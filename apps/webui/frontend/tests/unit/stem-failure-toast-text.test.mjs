// requirement: STEMS-15412
/**
 * A deck whose track has no stems yet says so in one calm plain sentence, never the code or id.
 *
 * Regression lines:
 * - if the stems probe fails with STEM_BUNDLE_NOT_INDEXED then the toast is info and reads "Deck N: this track has no stems yet"
 * - if it does then the code and stable_id stay in the detail only
 * - if any other stem error happens then the toast stays an error carrying its own text
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;
before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/stem-failure-toast.ts');
});

/** Shaped like RbApiError: message is `${code}: ${message}`, code is its own field. */
function apiError(status, code, message) {
	return Object.assign(new Error(`${code}: ${message}`), { status, code });
}

test('STEM_BUNDLE_NOT_INDEXED is a calm plain sentence with the code and id in detail only', () => {
	const err = apiError(
		502,
		'STEM_BUNDLE_NOT_INDEXED',
		"stable_id '15c3ca16abcd' is not in the published stem index"
	);
	const shown = mod.stemFailureToast(1, err);
	assert.equal(shown.kind, 'info');
	assert.equal(shown.headline, 'Deck 1: this track has no stems yet');
	assert.doesNotMatch(shown.headline, /[{}'"]|[A-Z]+_[A-Z_]+|15c3ca16/);
	assert.match(shown.detail, /STEM_BUNDLE_NOT_INDEXED/);
	assert.match(shown.detail, /15c3ca16abcd/);
});

test('other stem failures stay loud errors with their own text', () => {
	const corrupt = apiError(502, 'STEM_INDEX_CORRUPT', 'bad json');
	assert.deepEqual(mod.stemFailureToast(2, corrupt), {
		kind: 'error',
		headline: 'Deck 2 stems unavailable - STEM_INDEX_CORRUPT: bad json',
		detail: 'STEM_INDEX_CORRUPT: bad json'
	});
	const plain = mod.stemFailureToast(3, new Error('stem decode failed'));
	assert.equal(plain.kind, 'error');
	assert.equal(plain.headline, 'Deck 3 stems unavailable - stem decode failed');
	assert.equal(mod.stemFailureToast(4, 'boom').headline, 'Deck 4 stems unavailable - boom');
});
