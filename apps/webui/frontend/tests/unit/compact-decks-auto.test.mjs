/**
 * LIBUX-02 / LIBUX-11716: four-deck view goes compact on its own on a short window,
 * so the library keeps rows at 1280x800 and 1440x900.
 *
 * [if] an 800px or 838px tall window with the setting off is not compact [then STOP] rows vanish
 * [if] a 900px or taller window with the setting off is compact [then STOP] the setting is overridden
 * [if] the setting on is not compact at any height [then STOP] the owner's choice is lost
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

test('compactDecksActive follows the setting and short windows', async () => {
	const m = await loadTypeScriptModule('src/lib/rb/compact-decks-auto.ts');
	assert.equal(m.compactDecksActive(false, 800), true);
	assert.equal(m.compactDecksActive(false, 838), true);
	assert.equal(m.compactDecksActive(false, 900), false);
	assert.equal(m.compactDecksActive(false, 1080), false);
	assert.equal(m.compactDecksActive(true, 1080), true);
	assert.throws(() => m.compactDecksActive(false, Number.NaN), /height/);
});
