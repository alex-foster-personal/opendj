import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// LESSV-15737: three candidate LESS layouts behind ?less=a|b|c, none the default.

const prefs = await loadTypeScriptModule('src/lib/rb/deck-layout-prefs.ts');

test('if ?less=a, b or c does not pick that mock then the owner cannot compare the layouts', () => {
	assert.equal(prefs.lessMockVariantFromSearch('?less=a'), 'a');
	assert.equal(prefs.lessMockVariantFromSearch('?muted=1&less=b'), 'b');
	assert.equal(prefs.lessMockVariantFromSearch('?less=c'), 'c');
});

test('if no flag or an unknown value applies a mock then a mock became a default', () => {
	assert.equal(prefs.lessMockVariantFromSearch(''), null);
	assert.equal(prefs.lessMockVariantFromSearch('?muted=1'), null);
	const errors = [];
	const original = console.error;
	console.error = (msg) => errors.push(String(msg));
	try {
		assert.equal(prefs.lessMockVariantFromSearch('?less=z'), null);
	} finally {
		console.error = original;
	}
	assert.match(errors[0], /must be one of a\|b\|c; got z/);
});
