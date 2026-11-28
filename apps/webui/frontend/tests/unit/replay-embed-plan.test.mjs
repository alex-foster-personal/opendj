// SETREC-17116: the embeddable replay's pure frame folding (src/lib/sets/replay-embed-plan.ts).
// [if] an eq / crossfader / fader command does not land on the mixer field the components read [then] broken
// [if] seeking backwards gives a different mixer than playing forwards to the same time [then] broken
// [if] a deck with no play at t keeps a stable id, or a track missing from tracks.json gets an invented waveform [then] broken
// [if] two playing decks are both MASTER, or MASTER is not the earliest-started playing deck [then] broken
// [if] a deck empties when its recorded play ends, instead of holding the track paused [then] broken
// [if] a malformed tracks.json is accepted [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let plan;
before(async () => {
	plan = await loadTypeScriptModule('src/lib/sets/replay-embed-plan.ts');
});

const ev = (t, control, value, deck = null) => ({ t, control, value, kind: 'set', deck });
const play = (deck, stable_id, start_t, end_t) => ({
	deck,
	stable_id,
	title: `t${deck}`,
	artist: 'a',
	start_t,
	end_t,
	track_start_ms: 0,
	duration_ms: 30000,
	inferred: false
});
const doc = {
	kind: 'open_dj.replay',
	v: 1,
	title: 'demo',
	created_at: '2026-11-28T00:00:00Z',
	audio: { file: 'mix.m4a', duration_s: 40, set_offset_s: 0 },
	plays: [play(1, 'aaa', 0, 32), play(2, 'bbb', 8, 40)],
	initial: { 'mixer.crossfader': 0 },
	controls: [
		ev(0, 'deck.1.seek_ms', 0, 1),
		ev(0, 'deck.1.play', true, 1),
		ev(8, 'deck.2.seek_ms', 0, 2),
		ev(8, 'deck.2.play', true, 2),
		ev(12, 'mixer.crossfader', 0.25),
		ev(14, 'deck.1.eq.low', 0.1, 1),
		ev(20, 'mixer.crossfader', 1),
		ev(26, 'deck.2.filter', 0.3, 2),
		ev(32, 'deck.1.play', false, 1)
	],
	captured_controls: [],
	waveform: { hop_s: 0.02, low: [], mid: [], high: [] }
};
const tracks = {
	kind: 'open_dj.replay_tracks',
	v: 1,
	tracks: {
		aaa: {
			title: 'Kick',
			artist: 'Fixture',
			bpm: 124,
			key: '8A',
			duration_ms: 60000,
			anlz: { x: 1 }
		}
	}
};

test('[if] each live-driver mixer command is applied [then] it lands on the matching field, [else stop].', () => {
	const mixer = { crossfader: 0.5, channels: {}, stem_gain: {}, tempo: {} };
	assert.equal(
		plan.applyMixerCommand(mixer, { type: 'eq', deck: 1, band: 'low', value: 0.2 }),
		true
	);
	assert.equal(plan.applyMixerCommand(mixer, { type: 'crossfader', value: 0.7 }), true);
	assert.equal(plan.applyMixerCommand(mixer, { type: 'fader', deck: 2, value: 0.4 }), true);
	assert.equal(
		plan.applyMixerCommand(mixer, { type: 'stem_gain', deck: 2, stem: 'drums', value: 0.1 }),
		true
	);
	assert.equal(plan.applyMixerCommand(mixer, { type: 'master_mute', muted: true }), false);
	assert.equal(mixer.channels[1].eq_low, 0.2);
	assert.equal(mixer.crossfader, 0.7);
	assert.equal(mixer.channels[2].fader, 0.4);
	assert.equal(mixer.stem_gain[2].drums, 0.1);
});

test('[if] the mixer is folded to a time [then] it is the same whether reached forwards or backwards, [else stop].', () => {
	const at13 = plan.embedMixerAt(doc, [1, 2], 13);
	plan.embedMixerAt(doc, [1, 2], 30);
	assert.deepEqual(plan.embedMixerAt(doc, [1, 2], 13), at13);
	assert.equal(at13.crossfader, 0.25);
	assert.equal(plan.embedMixerAt(doc, [1, 2], 15).channels[1].eq_low, 0.1);
	assert.equal(plan.embedMixerAt(doc, [1, 2], 5).crossfader, 0);
});

test('[if] a deck has a play [then] it shows the sidecar facts, else the play, and no invented analysis, [else stop].', () => {
	const frame = plan.embedFrameAt(doc, [1, 2], tracks, 10);
	assert.equal(frame.decks[1].title, 'Kick');
	assert.equal(frame.decks[1].bpm, 124);
	assert.deepEqual(frame.decks[1].anlz, { x: 1 });
	assert.ok(Math.abs(frame.decks[1].position_ms - 10000) < 1);
	assert.equal(frame.decks[2].title, 't2');
	assert.equal(frame.decks[2].anlz, null);
	const empty = plan.embedDeckAt(undefined, tracks);
	assert.equal(empty.stable_id, null);
	assert.equal(empty.playing, false);
});

test('[if] two decks play [then] only the earliest-started one is MASTER, and it hands on when it stops, [else stop].', () => {
	const both = plan.embedFrameAt(doc, [1, 2], tracks, 16).decks;
	assert.equal(both[1].is_master, true);
	assert.equal(both[2].is_master, false);
	const after = plan.embedFrameAt(doc, [1, 2], tracks, 35).decks;
	assert.equal(after[1].is_master, false);
	assert.equal(after[2].is_master, true);
});

test('[if] a deck play has ended [then] the deck keeps that track, paused, [else stop].', () => {
	const deck1 = plan.embedFrameAt(doc, [1, 2], tracks, 36).decks[1];
	assert.equal(deck1.stable_id, 'aaa');
	assert.equal(deck1.playing, false);
	assert.ok(Math.abs(deck1.position_ms - 32000) < 1);
});

test('[if] tracks.json is not an open_dj.replay_tracks v1 document [then] it is refused, [else stop].', () => {
	assert.throws(
		() => plan.parseEmbedTracks({ kind: 'x', v: 1, tracks: {} }),
		/not an open_dj.replay_tracks/
	);
	assert.throws(
		() => plan.parseEmbedTracks({ kind: 'open_dj.replay_tracks', v: 1 }),
		/no tracks map/
	);
	assert.equal(plan.parseEmbedTracks(tracks).tracks.aaa.title, 'Kick');
});
