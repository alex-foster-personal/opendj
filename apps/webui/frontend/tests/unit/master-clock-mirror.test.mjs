// requirement: DECKUX-16567
// [if] the master plays at 128 BPM, pitch 1, at beat 5.5 [then] next beat index 6 is 0.5 beats and 234.4 ms away
// [if] the master runs at pitch 1.05 [then] the wall ms shrink by 1.05, the beats do not
// [if] there is no master or no trusted grid [then] available is false with the reason and its words
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let clock;
let mirror;
before(async () => {
	clock = await loadTypeScriptModule('src/lib/rb/master-clock.ts');
	mirror = await loadTypeScriptModule('src/lib/rb/master-clock-mirror.ts');
});

const BEAT_S = 60 / 128;
const beats = Array.from({ length: 400 }, (_, i) => ({
	t: 0.2 + i * BEAT_S,
	n: (i % 4) + 1,
	bpm: 128
}));
const at = (i) => 0.2 + i * BEAT_S;

function block(positionSec, pitch) {
	const result = clock.masterClockFrom({ hasMaster: true, beats, positionSec, phrases: [] });
	return mirror.masterClockMirror({ masterDeck: 2, result, positionMs: positionSec * 1000, pitch });
}

test('at beat 5.5 the next beat, bar and phrase are named in beats and ms', () => {
	const b = block(at(5.5), 1);
	assert.equal(b.available, true);
	assert.equal(b.master_deck, 2);
	assert.equal(b.bpm, 128);
	assert.equal(b.beat_index, 5.5);
	assert.equal(b.beat_in_bar, 2);
	assert.equal(b.beat_in_phrase, 6);
	assert.deepEqual([b.next_beat.index, b.next_bar.index, b.next_phrase.index], [6, 8, 16]);
	assert.equal(b.next_beat.in_beats, 0.5);
	assert.ok(Math.abs(b.next_beat.in_ms - 234.4) < 0.11, `in_ms ${b.next_beat.in_ms}`);
	assert.equal(b.phrase_beats, 16);
	assert.equal(b.beats_per_bar, 4);
});

test('pitch 1.05 shrinks the wall ms, not the beats, and lifts the bpm', () => {
	const flat = block(at(5.5), 1);
	const up = block(at(5.5), 1.05);
	assert.equal(up.next_phrase.in_beats, flat.next_phrase.in_beats);
	assert.ok(Math.abs(up.next_phrase.in_ms - flat.next_phrase.in_ms / 1.05) < 0.2);
	assert.equal(up.bpm, 134.4);
});

test('no master and no grid say why', () => {
	for (const [input, reason] of [
		[{ hasMaster: false, beats, positionSec: 1, phrases: [] }, 'no_master'],
		[{ hasMaster: true, beats: null, positionSec: 1, phrases: [] }, 'no_beatgrid']
	]) {
		const b = mirror.masterClockMirror({
			masterDeck: null,
			result: clock.masterClockFrom(input),
			positionMs: 0,
			pitch: 1
		});
		assert.equal(b.available, false);
		assert.equal(b.reason, reason);
		assert.match(b.reason_text, /^No click track: /);
		assert.equal(b.next_beat, null);
	}
});
