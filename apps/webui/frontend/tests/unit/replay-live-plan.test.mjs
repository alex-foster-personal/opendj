// SETREC-17109: the live replay driver's pure planning (src/lib/sets/replay-live-plan.ts).
// [if] a recorded eq / fader / filter / trim / crossfader event maps to no command [then] broken
// [if] master volume or master mute is replayed over the recorded mix [then] broken
// [if] a deck holding the wrong track is not loaded, or a pending load is re-sent every tick [then] broken
// [if] a playing deck that drifted past the threshold is not re-seeked, or one inside it is [then] broken
// [if] a deck the set stopped keeps playing [then] broken
// [if] replay= with a session id does not resolve to the replay-live route [then] broken
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let plan;
before(async () => {
	plan = await loadTypeScriptModule('src/lib/sets/replay-live-plan.ts');
});

const play = (deck, stable_id, start_t, end_t, track_start_ms = 0) => ({
	deck,
	stable_id,
	title: 'x',
	artist: 'y',
	start_t,
	end_t,
	track_start_ms,
	duration_ms: null,
	inferred: true
});
const view = (p, playing, positionMs) => ({
	deck: p?.deck ?? 1,
	play: p,
	playing,
	positionMs,
	inferred: true
});

test('[if] mixer events on any of the four channels arrive [then] each maps to its command, [else stop].', () => {
	assert.deepEqual(plan.replayCommandFor('deck.3.eq.low', 0.2), {
		type: 'eq',
		deck: 3,
		band: 'low',
		value: 0.2
	});
	assert.deepEqual(plan.replayCommandFor('deck.4.fader', 0.75), {
		type: 'fader',
		deck: 4,
		value: 0.75
	});
	assert.deepEqual(plan.replayCommandFor('deck.2.filter', 0.9), {
		type: 'filter',
		deck: 2,
		value: 0.9
	});
	assert.deepEqual(plan.replayCommandFor('deck.1.trim', 0.5), {
		type: 'trim',
		deck: 1,
		value: 0.5
	});
	assert.deepEqual(plan.replayCommandFor('mixer.crossfader', 1.4), {
		type: 'crossfader',
		value: 1
	});
	assert.deepEqual(plan.replayCommandFor('deck.2.assign', 0.5), {
		type: 'assign',
		deck: 2,
		assign: 'THRU'
	});
	assert.deepEqual(plan.replayCommandFor('deck.1.stem.drums.gain', 0), {
		type: 'stem_gain',
		deck: 1,
		stem: 'drums',
		value: 0
	});
	assert.deepEqual(plan.replayCommandFor('deck.1.tempo', 1.02), {
		type: 'tempo',
		deck: 1,
		ratio: 1.02
	});
});

test('[if] master, transport or unknown ids arrive [then] they map to null, [else stop].', () => {
	for (const id of [
		'mixer.master_volume',
		'mixer.master_mute',
		'deck.1.play',
		'deck.1.seek_ms',
		'deck.5.fader'
	]) {
		assert.equal(plan.replayCommandFor(id, 0.5), null, id);
	}
	assert.equal(plan.replayCommandFor('deck.1.fader', 'loud'), null);
});

test('[if] the deck holds another track [then] one load is planned and not repeated while pending, [else stop].', () => {
	const p = play(2, 'bbb', 10, 40);
	const live = { stable_id: 'aaa', playing: false, position_ms: 0 };
	assert.deepEqual(plan.planDeckCommands(2, view(p, true, 1000), live, null), [
		{ type: 'load', deck: 2, stable_id: 'bbb', replace_playing: true }
	]);
	assert.deepEqual(plan.planDeckCommands(2, view(p, true, 1000), live, 'bbb'), []);
});

test('[if] the loaded deck drifted or is paused [then] it is seeked and played; inside the threshold it is left alone, [else stop].', () => {
	const p = play(1, 'aaa', 0, 60);
	assert.deepEqual(
		plan.planDeckCommands(
			1,
			view(p, true, 20000),
			{ stable_id: 'aaa', playing: false, position_ms: 0 },
			null
		),
		[
			{ type: 'seek', deck: 1, position_ms: 20000 },
			{ type: 'play', deck: 1, playing: true }
		]
	);
	assert.deepEqual(
		plan.planDeckCommands(
			1,
			view(p, true, 20000),
			{ stable_id: 'aaa', playing: true, position_ms: 19000 },
			null
		),
		[]
	);
});

test('[if] the set has stopped a deck [then] the real deck is paused, [else stop].', () => {
	const p = play(1, 'aaa', 0, 30);
	assert.deepEqual(
		plan.planDeckCommands(
			1,
			view(p, false, null),
			{ stable_id: 'aaa', playing: true, position_ms: 5 },
			null
		),
		[{ type: 'play', deck: 1, playing: false }]
	);
	assert.deepEqual(
		plan.planDeckCommands(
			1,
			view(null, false, null),
			{ stable_id: 'q', playing: true, position_ms: 5 },
			null
		),
		[{ type: 'play', deck: 1, playing: false }]
	);
});

test('[if] replay= names a session, a path or junk [then] it resolves or throws, [else stop].', () => {
	assert.equal(
		plan.replayBundleBase('2026-11-28T10-00-00'),
		'/api/v1/sets/2026-11-28T10-00-00/replay-live/'
	);
	assert.equal(plan.replayBundleBase('/bundles/x'), '/bundles/x/');
	assert.equal(plan.replayBundleBase('http://h/b/'), 'http://h/b/');
	assert.throws(
		() => plan.replayBundleBase('../etc passwd'),
		/neither a bundle URL nor a recorded session id/
	);
});

test('[if] a replay starts [then] each deck starts at initial, else first recorded, else rest value, [else stop].', () => {
	const doc = {
		initial: { 'deck.1.fader': 0.85 },
		controls: [
			{ t: 1, control: 'deck.2.fader', value: 0, kind: 'set', deck: 2 },
			{ t: 2, control: 'deck.2.eq.low', value: 0, kind: 'set', deck: 2 },
			{ t: 3, control: 'deck.2.eq.low', value: 0.5, kind: 'set', deck: 2 }
		]
	};
	const cmds = plan.startingCommands(doc, [1, 2]);
	const find = (type, deck, band) =>
		cmds.find((c) => c.type === type && c.deck === deck && (band === undefined || c.band === band));
	assert.equal(find('fader', 1).value, 0.85);
	assert.equal(find('fader', 2).value, 0);
	assert.equal(find('eq', 2, 'low').value, 0);
	assert.equal(find('trim', 1).value, 0.5);
	assert.equal(find('filter', 2).value, 0.5);
	assert.deepEqual(cmds.at(-1), { type: 'crossfader', value: 0.5 });
	assert.equal(cmds.filter((c) => c.deck === 3).length, 0);
});

test('[if] events are read [then] only set events in (from, to] come back, [else stop].', () => {
	const doc = {
		initial: {},
		controls: [
			{ t: 1, control: 'deck.1.fader', value: 0.2, kind: 'set', deck: 1 },
			{ t: 2, control: 'deck.1.cue', value: null, kind: 'trigger', deck: 1 },
			{ t: 3, control: 'deck.1.fader', value: 0.4, kind: 'set', deck: 1 }
		]
	};
	assert.deepEqual(
		plan.eventsBetween(doc, 1, 3).map((e) => e.t),
		[3]
	);
	assert.deepEqual(
		plan.eventsBetween(doc, -1, 2.5).map((e) => e.t),
		[1]
	);
});
