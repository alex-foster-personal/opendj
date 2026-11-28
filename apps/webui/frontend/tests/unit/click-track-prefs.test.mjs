// requirement: DECKUX-16566
// [if] the click track prefs default off, accept a non-boolean blob, or a setter skips localStorage or the disk PUT [then] this fails, [else stop].
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/click-track-prefs.ts');
});

test('DECKUX-16566 both click line sets default on', () => {
	assert.deepEqual(mod.CLICK_TRACK_PREF_DEFAULTS, {
		wave_click_beats: true,
		wave_click_phrases: true
	});
});

test('DECKUX-16566 a stored blob keeps booleans, skips absent keys, and refuses anything else', () => {
	assert.deepEqual(mod.validateClickTrackPrefFields({}, 'k'), {});
	assert.deepEqual(mod.validateClickTrackPrefFields({ wave_click_beats: false }, 'k'), {
		wave_click_beats: false
	});
	assert.throws(
		() => mod.validateClickTrackPrefFields({ wave_click_phrases: 'no' }, 'k'),
		/k: .*wave_click_phrases/
	);
});

test('DECKUX-16566 each setter writes state, persists and PUTs only its own key', () => {
	const state = { ...mod.CLICK_TRACK_PREF_DEFAULTS };
	const patches = [];
	let persisted = 0;
	const set = mod.makeClickTrackSetters(
		state,
		() => persisted++,
		(p) => patches.push(p)
	);
	set.setWaveClickBeats(false);
	set.setWaveClickPhrases(false);
	assert.deepEqual(state, { wave_click_beats: false, wave_click_phrases: false });
	assert.equal(persisted, 2);
	assert.deepEqual(patches, [{ wave_click_beats: false }, { wave_click_phrases: false }]);
});
