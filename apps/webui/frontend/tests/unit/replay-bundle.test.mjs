// SETREC-16796: the hosted replay's time-to-state fold (src/lib/sets/replay-bundle.ts).
// [if] a set event after t changes the state at t [then] broken
// [if] a trigger stays lit past TRIGGER_FLASH_S [then] broken
// [if] transport events exist but the deck playhead ignores them [then] broken
// [if] a deck with only a play row gets no inferred playhead [then] broken
// [if] parseReplayDoc accepts out-of-order controls [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let rb;
before(async () => {
	rb = await loadTypeScriptModule('src/lib/sets/replay-bundle.ts');
});

function doc(controls, plays = []) {
	return {
		kind: 'open_dj.replay',
		v: 1,
		title: 't',
		created_at: '2026-11-23T00:00:00Z',
		audio: { file: 'mix.m4a', duration_s: 60, set_offset_s: 0 },
		plays,
		initial: { 'mixer.crossfader': 0 },
		controls,
		captured_controls: [],
		waveform: { hop_s: 0.02, low: [], mid: [], high: [] }
	};
}

const set = (t, control, value, deck = null) => ({ t, control, value, kind: 'set', deck });

test('[if] a set event lands after t [then] the state at t keeps the earlier value, [else stop].', () => {
	const d = doc([set(1, 'mixer.crossfader', 0.3), set(5, 'mixer.crossfader', 0.9)]);
	assert.equal(rb.replayStateAt(d, 0.5).values['mixer.crossfader'], 0);
	assert.equal(rb.replayStateAt(d, 1).values['mixer.crossfader'], 0.3);
	assert.equal(rb.replayStateAt(d, 4.99).values['mixer.crossfader'], 0.3);
	assert.equal(rb.replayStateAt(d, 5).values['mixer.crossfader'], 0.9);
});

test('[if] a trigger fired [then] it is lit only inside TRIGGER_FLASH_S, [else stop].', () => {
	const d = doc([{ t: 2, control: 'deck.1.hot_cue.A', value: 1, kind: 'trigger', deck: 1 }]);
	assert.ok('deck.1.hot_cue.A' in rb.replayStateAt(d, 2.1).flashing);
	assert.ok(!('deck.1.hot_cue.A' in rb.replayStateAt(d, 2 + rb.TRIGGER_FLASH_S + 0.01).flashing));
});

test('[if] transport events exist [then] the deck playhead follows seek, play and tempo, [else stop].', () => {
	const d = doc([
		set(1, 'deck.1.seek_ms', 10000, 1),
		set(1, 'deck.1.play', true, 1),
		set(3, 'deck.1.tempo', 1.5, 1),
		set(5, 'deck.1.play', false, 1)
	]);
	const at4 = rb.replayStateAt(d, 4).decks[1];
	assert.equal(at4.inferred, false);
	assert.equal(at4.positionMs, 10000 + 2000 + 1500);
	const at9 = rb.replayStateAt(d, 9).decks[1];
	assert.equal(at9.playing, false);
	assert.equal(at9.positionMs, 10000 + 2000 + 3000);
});

test('[if] a deck has only a play row [then] its playhead is inferred at 1x inside the play, [else stop].', () => {
	const play = {
		deck: 2,
		stable_id: 'x',
		title: 'T',
		artist: 'A',
		start_t: 10,
		end_t: 30,
		track_start_ms: 5000,
		duration_ms: 200000,
		inferred: true
	};
	const d = doc([], [play]);
	const before10 = rb.replayStateAt(d, 5).decks[2];
	assert.equal(before10.positionMs, null);
	assert.equal(before10.play.title, 'T');
	const at15 = rb.replayStateAt(d, 15).decks[2];
	assert.equal(at15.inferred, true);
	assert.equal(at15.positionMs, 10000);
});

test('[if] controls are out of order or the kind is wrong [then] parseReplayDoc throws, [else stop].', () => {
	assert.throws(() => rb.parseReplayDoc(doc([set(5, 'a', 1), set(1, 'a', 2)])), /out of order/);
	assert.throws(() => rb.parseReplayDoc({ ...doc([]), kind: 'nope' }), /kind/);
	assert.equal(rb.parseReplayDoc(doc([set(1, 'a', 1)])).controls.length, 1);
});

test('[if] a control was never captured [then] unitValue is null, not a default, [else stop].', () => {
	assert.equal(rb.unitValue({}, 'deck.1.fader'), null);
	assert.equal(rb.unitValue({ 'deck.1.fader': 1.4 }, 'deck.1.fader'), 1);
});
