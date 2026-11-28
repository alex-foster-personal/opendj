/**
 * #14911 / DECK-KEY-01: both engines copy a track's key fields onto a deck by
 * one rule (applyTrackKeyFields), so the same TrackOut shows the same key,
 * guess and source whichever engine loaded it, and nothing of the previous
 * track's key survives a load.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let keys;

before(async () => {
	keys = await loadTypeScriptModule('src/lib/rb/deck-key-fields.ts');
});

const blank = () => ({ key: '3B', key_guess: '4A', key_source: 'rekordbox' });

test('[if] the same TrackOut loads on either engine [then] the deck key fields are identical, nothing of the old track kept [else stop].', () => {
	const cases = [
		{ key: '8A', key_guess: null, key_source: 'own' },
		{ key: null, key_guess: '8A', key_source: 'guess' },
		{ key: '11B', key_source: 'mik_tag' },
		{}
	];
	for (const track of cases) {
		const webAudio = blank();
		const rust = blank();
		keys.applyTrackKeyFields(webAudio, track);
		keys.applyTrackKeyFields(rust, track);
		assert.deepEqual(rust, webAudio);
		assert.deepEqual(rust, {
			key: track.key ?? null,
			key_guess: track.key_guess ?? null,
			key_source: track.key_source ?? null
		});
	}
});
