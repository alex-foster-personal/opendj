/**
 * @pytest.mark.requirement DECKCTL-16140
 * Issue #9769: rekordbox Hot Cue Auto Load.
 *
 * [if] the setting is missing or not on by default (today's behaviour) [then] fail
 * [if] with it off a loaded track's pads show its stored cues, or the stored cues change [then] fail
 * [if] with it off a pad saved after the load does not show [then] fail
 * [if] changing the setting alters a deck that is already loaded [then] fail
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, describe, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

const ENGINE_SRC = readFileSync(
	new URL('../../src/lib/rb/audio-engine.svelte.ts', import.meta.url),
	'utf8'
);

let autoLoad;
let deckDefaults;
let catalog;

before(async () => {
	autoLoad = await loadTypeScriptModule('src/lib/rb/hot-cue-auto-load.ts');
	deckDefaults = await loadTypeScriptModule('src/lib/rb/deck-default-prefs.ts');
	catalog = await loadTypeScriptModule('src/lib/settings/catalog.ts');
});

const cue = (slot, in_ms) => ({ slot, kind: 'hot_cue', in_ms, out_ms: null });
const stored = () => [
	{ slot: 'A', cue: cue('A', 1000), revision: 'a1' },
	{ slot: 'B', cue: cue('B', 2000), revision: 'b1' },
	{ slot: 'C', cue: null, revision: 'c0' }
];
const slotsOf = (rows) => rows.filter((r) => r.cue !== null).map((r) => r.slot);

describe('DECKCTL-9769 Hot Cue Auto Load', () => {
	test('the setting exists as a boolean Settings row and defaults on', () => {
		const row = catalog.SETTINGS_CATALOG.find((s) => s.id === 'hot_cue_auto_load');
		assert.ok(row, 'catalog row hot_cue_auto_load');
		assert.equal(row.implemented, true);
		assert.equal(row.control.kind, 'boolean');
		assert.equal(deckDefaults.DECK_DEFAULT_PREF_DEFAULTS.hot_cue_auto_load, true);
	});

	test('on: a load puts every stored hot cue on the pads, as before', () => {
		assert.deepEqual(slotsOf(autoLoad.holdStoredHotCues(1, stored(), true)), ['A', 'B']);
		assert.deepEqual(slotsOf(autoLoad.visibleHotCueSlots(1, stored())), ['A', 'B']);
	});

	test('off: the pads start empty and the stored cues are left as they were', () => {
		const rows = stored();
		const before = JSON.stringify(rows);
		assert.deepEqual(slotsOf(autoLoad.holdStoredHotCues(2, rows, false)), []);
		assert.equal(JSON.stringify(rows), before, 'the stored slot rows are not changed');
		assert.deepEqual(
			slotsOf(autoLoad.visibleHotCueSlots(2, stored())),
			[],
			'a re-read still hides them'
		);
	});

	test('off: a pad saved after the load shows, held pads stay empty', () => {
		autoLoad.holdStoredHotCues(3, stored(), false);
		const afterSave = [
			{ slot: 'A', cue: cue('A', 1000), revision: 'a1' },
			{ slot: 'B', cue: cue('B', 2500), revision: 'b2' },
			{ slot: 'C', cue: cue('C', 3000), revision: 'c1' }
		];
		assert.deepEqual(slotsOf(autoLoad.visibleHotCueSlots(3, afterSave)), ['B', 'C']);
	});

	test('a change of the setting leaves a loaded deck alone until its next load', () => {
		autoLoad.holdStoredHotCues(4, stored(), false);
		autoLoad.holdStoredHotCues(1, stored(), true);
		assert.deepEqual(
			slotsOf(autoLoad.visibleHotCueSlots(4, stored())),
			[],
			'deck 4 keeps its own load'
		);
		assert.deepEqual(
			slotsOf(autoLoad.holdStoredHotCues(4, stored(), true)),
			['A', 'B'],
			'the next load follows the setting'
		);
	});

	test('wiring: the engine load holds by the pref and the post-save refresh filters the same way', () => {
		assert.match(ENGINE_SRC, /holdStoredHotCues\(deck, hotCueSlots, uiPrefs\.hot_cue_auto_load\)/);
		assert.match(ENGINE_SRC, /_hotCuesFromSlots\(visibleHotCueSlots\(deck, slots\)\)/);
	});
});
