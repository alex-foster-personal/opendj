// requirement: PERFMODE-16122
// [if] Gig is left with the master deck playing [then] the master's track is the carry [else stop]
// [if] no deck plays [then] nothing is carried [else stop]
// [if] Gig is returned to while the library still plays the carry at 70 s [then] the deck seeks to
//   70 s within the stated tolerance, plays, and the library playback stops [else stop]
// [if] the deck takes 1.5 s to get its track back [then] it seeks to where the library is then, and the library stops only after the deck is told to play [else stop]
// [if] the deck never gets its track back [then] the return reports it and does nothing else [else stop]
import assert from 'node:assert/strict';
import test from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const carryMod = await loadTypeScriptModule('src/lib/rb/gig-carry.ts');

const EMPTY = {
	stable_id: null,
	playing: false,
	is_master: false,
	position_ms: 0,
	duration_ms: null
};
function _decks(over) {
	return (deck) => ({ ...EMPTY, ...(over[deck] ?? {}) });
}

test('the master deck carries when it plays', () => {
	const read = _decks({
		1: { stable_id: 'a', playing: true, position_ms: 1000, duration_ms: 200_000 },
		3: {
			stable_id: 'm',
			playing: true,
			is_master: true,
			position_ms: 61_000,
			duration_ms: 300_000,
			title: 'Blue Monday'
		}
	});
	assert.deepEqual(carryMod.pickCarry(read), {
		deck: 3,
		stable_id: 'm',
		position_ms: 61_000,
		duration_ms: 300_000,
		playing: true,
		title: 'Blue Monday'
	});
});

test('with no master playing the first playing deck carries; a paused room carries nothing', () => {
	assert.equal(
		carryMod.pickCarry(
			_decks({
				2: { stable_id: 'b', playing: true, position_ms: 5, duration_ms: 9 },
				1: { stable_id: 'x', is_master: true, duration_ms: 9 }
			})
		).deck,
		2
	);
	assert.equal(
		carryMod.pickCarry(_decks({ 1: { stable_id: 'x', is_master: true, duration_ms: 9 } })),
		null
	);
});

test('the exit plan pauses only playing decks and reads the carry', async () => {
	const paused = [];
	const plan = carryMod.createGigExitPlan(
		{
			read: _decks({
				2: { stable_id: 'b', playing: true, duration_ms: 9 },
				4: { stable_id: 'd', duration_ms: 9 }
			}),
			pause: async (deck) => paused.push(deck),
			reportError: (m) => assert.fail(m)
		},
		() => {},
		30_000
	);
	plan.pauseDecks();
	assert.deepEqual(paused, [2]);
	assert.equal(plan.readCarry().stable_id, 'b');
	assert.equal(plan.graceMs, 30_000);
});

const CARRY = { deck: 2, stable_id: 'm', position_ms: 61_000, duration_ms: 300_000, playing: true };
const POSITION_TOLERANCE_MS = 250;

function _deps(readDeck, log) {
	let now = 0;
	return {
		read: readDeck,
		pause: async () => {},
		dispatch: async (step) => log.push(step),
		reportError: (m) => log.push({ error: m }),
		now: () => now,
		sleep: async (ms) => {
			now += ms;
		}
	};
}

test('a return seeks the carried deck to the library position and plays; the library stops', async () => {
	const log = [];
	let stopped = 0;
	const playback = {
		stable_id: 'm',
		read: () => ({ position_ms: 70_040.6, playing: true }),
		stop: () => {
			stopped += 1;
		}
	};
	await carryMod.carryBackToGig(CARRY, playback, _deps(_decks({ 2: { stable_id: 'm' } }), log));
	assert.equal(stopped, 1);
	assert.equal(log[0].type, 'seek');
	assert.equal(log[0].deck, 2);
	assert.ok(
		Math.abs(log[0].position_ms - 70_040) <= POSITION_TOLERANCE_MS,
		`position ${log[0].position_ms}`
	);
	assert.deepEqual(log[1], { type: 'play', deck: 2, playing: true });
});

test('a library preview paused by the user returns the deck paused at that point', async () => {
	const log = [];
	const playback = {
		stable_id: 'm',
		read: () => ({ position_ms: 80_000, playing: false }),
		stop() {}
	};
	await carryMod.carryBackToGig(CARRY, playback, _deps(_decks({ 2: { stable_id: 'm' } }), log));
	assert.deepEqual(log, [{ type: 'seek', deck: 2, position_ms: 80_000, exact: true }]);
});

test('with no library playback the deck resumes where it was left', async () => {
	const log = [];
	await carryMod.carryBackToGig(CARRY, null, _deps(_decks({ 2: { stable_id: 'm' } }), log));
	assert.deepEqual(log, [
		{ type: 'seek', deck: 2, position_ms: 61_000, exact: true },
		{ type: 'play', deck: 2, playing: true }
	]);
});

test('a deck that never gets its track back is reported and left alone', async () => {
	const log = [];
	let stopped = 0;
	const playback = {
		stable_id: 'm',
		read: () => ({ position_ms: 1, playing: true }),
		stop: () => {
			stopped += 1;
		}
	};
	await carryMod.carryBackToGig(CARRY, playback, _deps(_decks({}), log));
	assert.equal(log.length, 1);
	assert.match(log[0].error, /did not get m back/);
	assert.equal(stopped, 0, 'the library keeps playing when the deck could not take over');
});

test('a return after the grace seeks to where the library is once the deck holds its track, not where it was at return', async () => {
	const log = [];
	const deps = _deps(() => EMPTY, log);
	let loadedAt = null;
	// The deck reloads its track 1.5 s after the return (the engine was released).
	deps.read = () => {
		if (loadedAt === null && deps.now() >= 1_500) loadedAt = deps.now();
		return loadedAt === null ? EMPTY : { ...EMPTY, stable_id: 'm' };
	};
	const playback = {
		stable_id: 'm',
		read: () => ({ position_ms: 70_000 + deps.now(), playing: true }),
		stop() {}
	};
	await carryMod.carryBackToGig(CARRY, playback, deps);
	assert.equal(log[0].type, 'seek');
	assert.ok(
		Math.abs(log[0].position_ms - 71_500) <= POSITION_TOLERANCE_MS,
		`seek ${log[0].position_ms}, the library was at 71500 when the deck could take over`
	);
});

test('the library keeps playing until the deck has been told to play, so the handback has no gap', async () => {
	const log = [];
	const playback = {
		stable_id: 'm',
		read: () => ({ position_ms: 70_000, playing: true }),
		stop: () => log.push({ stop: true })
	};
	await carryMod.carryBackToGig(CARRY, playback, _deps(_decks({ 2: { stable_id: 'm' } }), log));
	assert.deepEqual(
		log.map((e) => e.type ?? (e.stop ? 'stop' : 'error')),
		['seek', 'play', 'stop']
	);
});
