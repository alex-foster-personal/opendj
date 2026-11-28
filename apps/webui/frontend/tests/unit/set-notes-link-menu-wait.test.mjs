/**
 * Issue #11666: the set-notes right-click wait must name the menu fallback when
 * no Link to: row appears within 10 s.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const MOD = 'tests/e2e/support/set-notes-link-menu.ts';

test('if the context menu has no link suggestion within 10 s then the failure names the fallback text', async () => {
	const { linkSuggestionPollValue } = await loadTypeScriptModule(MOD);
	for (const fallback of ['Searching...', 'No matching tracks', 'Search failed: timeout']) {
		const miss = linkSuggestionPollValue(0, null, fallback);
		assert.match(miss, /no set-notes-link-suggestion within 10 s/);
		assert.ok(miss.includes(`menu shows: ${fallback}`));
	}
});

test('if the assertion omits menu fallback text then the poll verdict is defective', async () => {
	const { linkSuggestionPollValue } = await loadTypeScriptModule(MOD);
	const miss = linkSuggestionPollValue(0, null, 'No matching tracks');
	assert.match(miss, /menu shows:/);
	assert.doesNotMatch(miss, /^ok$/);
	assert.equal(
		linkSuggestionPollValue(0, null, ''),
		'no set-notes-link-suggestion within 10 s; menu shows: (menu fallback empty)'
	);
});

test('if a Link to: suggestion is visible then the @webkit search path may still use a 10 s cap elsewhere', async () => {
	const { linkSuggestionPollValue, LINK_SUGGESTION_PREFIX } = await loadTypeScriptModule(MOD);
	assert.ok(LINK_SUGGESTION_PREFIX.test('Link to: Artist - Title'));
	assert.equal(linkSuggestionPollValue(1, 'Link to: webkit-fixture', null), 'ok');
	assert.notEqual(linkSuggestionPollValue(1, 'Loading track…', null), 'ok');
});
