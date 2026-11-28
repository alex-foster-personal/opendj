// requirement: LINK-15
// requirement: LINK-17
// BEAT SYNC under Ableton Link (Sat 10 Oct 2026): while the Link session runs, every
// BEAT SYNC deck phase-locks to the SESSION timeline itself ("the click track"), with
// its own tempo-bend lock, instead of to this laptop's master deck. No master-to-follower
// chain, so a Link trim on the master cannot drop a follower.
//
// [if] two BEAT SYNC decks follow a Link session while the master is trimmed at 4 Hz
//      [then] master and followers stay inside 5 ms of the session beat the whole time
// [if] a BEAT SYNC deck sits a whole beat off the session bar [then] that bar offset is
//      reported for that deck and kept, never walked
// [if] a BEAT SYNC deck's grid tempo differs from the session [then] its base goes
//      through the tempo-only trim (never a tempo command, never a seek)
// [if] a deck has BEAT SYNC off [then] Link leaves it alone (control)
import assert from 'node:assert/strict';
import { before, beforeEach, describe, test } from 'node:test';

import { driveClock } from './driven-clock.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const BASE = 'http://127.0.0.1:9';
const OFFSET_US = 5e9; // Link host time = page ms * 1000 + 5e9; session beat at ctx t is 2t
let session;
let player;
let owner;
let chase;

before(async () => {
	({ session, player, owner, chase } = await loadTypeScriptModule(
		'tests/unit/fixtures/link-session-entry.ts',
		{ viteApiBase: BASE }
	));
});

const grid = (bpm) =>
	Array.from({ length: 4000 }, (_, i) => ({ n: (i % 4) + 1, bpm, t: (i * 60) / bpm }));
const G120 = grid(120);
const linkNow = () => Math.round(performance.now() * 1000 + OFFSET_US);
const ctxNow = () => performance.now() / 1000;

let world;
let polls;
let dispatched;
let trims;
let bases;
let plays;
let sim;

function json(value, status = 200) {
	return new Response(JSON.stringify(value), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}

globalThis.fetch = async (request) => {
	const url = new URL(request.url);
	if (url.pathname === '/api/v1/link/clock/ping') return json({ link_now_us: linkNow() });
	if (url.pathname === '/api/v1/link/clock') {
		polls += 1;
		// A slow clock route (rehearsal round 2: up to 20 s under load). The reply is
		// stamped when it is SENT, like the real route, so it is not stale on arrival.
		if (world.clockSlowUntil !== undefined && performance.now() < world.clockSlowUntil) {
			await new Promise((r) => setTimeout(r, world.clockSlowUntil - performance.now()));
		}
		if (world.wobbleMaster) wobble(1);
		const now = linkNow();
		const beat = ((now - OFFSET_US) * world.bpm) / 60e6;
		return json({
			enabled: true,
			connected: true,
			peers: 1,
			bpm: world.bpm,
			quantum: 4,
			link_now_us: now,
			start_us: OFFSET_US,
			beat,
			phase: ((beat % 4) + 4) % 4,
			playing: null,
			role: 'following',
			carabiner: '127.0.0.1:17000',
			error: null
		});
	}
	return json({ detail: 'unrouted' }, 404);
};

/**
 * Decks whose audio integrates the scheduled tempo on the real clock, times a
 * per-deck `rate` error (the audio running off what the grid says), so the
 * locks have to keep bending for the whole run.
 */
function simEngine(decks) {
	sim = {};
	const t0 = ctxNow();
	// TEMPO-OFFSET-01: a deck plays at base (st.pitch) x its Link offset; a trim moves the
	// offset only, a base write moves st.pitch and keeps the offset.
	for (const [deck, d] of Object.entries(decks))
		sim[deck] = {
			anchorT: t0,
			anchorPos: d.pos,
			ratio: d.ratio ?? 1,
			offset: 1,
			rate: d.rate ?? 1
		};
	const reanchor = (deck) => {
		const t = ctxNow();
		sim[deck].anchorPos = pos(deck, t);
		sim[deck].anchorT = t;
	};
	const pos = (deck, t) => {
		const s = sim[deck];
		return s.anchorPos + (t - s.anchorT) * s.ratio * s.rate;
	};
	return {
		pos,
		port: {
			contextNow: ctxNow,
			outputTimestamp: () => {
				const p = performance.now();
				return { contextTime: p / 1000, performanceTime: p };
			},
			positionSec: (deck, t) => pos(deck, t),
			trimTempo: async (deck, ratio) => {
				if (decks[deck].failAfterMs !== undefined) {
					trims.push([deck, ratio, 'failing']);
					await new Promise((r) => setTimeout(r, decks[deck].failAfterMs));
					throw new Error('schedule refused by the engine');
				}
				if (decks[deck].hang) {
					trims.push([deck, ratio, 'hung']);
					return new Promise(() => {}); // a schedule that never comes back
				}
				reanchor(deck);
				sim[deck].offset = ratio / player.deckStates[deck].pitch;
				sim[deck].ratio = ratio;
				trims.push([deck, ratio]);
			},
			setBaseTempo: async (deck, ratio) => {
				reanchor(deck);
				player.deckStates[deck].pitch = ratio;
				sim[deck].ratio = ratio * sim[deck].offset;
				bases.push([deck, ratio]);
			},
			releaseTrim: async (deck) => {
				if (sim[deck] === undefined) return;
				reanchor(deck);
				sim[deck].offset = 1;
				sim[deck].ratio = player.deckStates[deck].pitch;
			},
			transportLeadSec: () => 0.02,
			play: async (deck, at) => plays.push([deck, at]),
			pause: async () => {}
		}
	};
}

/**
 * An adversarial master: on every poll its audio sits 3 ms the other side of the
 * session beat, so the Link lock must re-trim it on every poll (4 Hz), which is
 * exactly what used to drop every Web Audio follower lock.
 */
function wobble(deck) {
	const s = sim[deck];
	const t = ctxNow();
	s.sign = s.sign === 1 ? -1 : 1;
	s.anchorPos = t + s.sign * 0.003;
	s.anchorT = t;
}

/** True beat-phase error (ms, nearest beat) of a 120 BPM-grid deck vs the session, from the simulation. */
function trueErrorMs(engine, deck) {
	const t = ctxNow();
	const beats = 2 * engine.pos(deck, t) - 2 * t;
	return (beats - Math.round(beats)) * 500;
}

beforeEach(() => {
	session.stopLinkSession();
	world = { bpm: 120 };
	polls = 0;
	dispatched = [];
	trims = [];
	bases = [];
	plays = [];
	for (const deck of [1, 2, 3, 4]) {
		Object.assign(player.deckStates[deck], {
			is_master: false,
			playing: false,
			anlz: null,
			pitch: 1,
			position_ms: 0,
			beat_sync_enabled: false
		});
	}
});

async function start(engine) {
	session.installLinkSession(engine.port, async (command) => {
		dispatched.push(command);
		player.deckStates[command.deck].pitch = command.ratio;
	});
	await session.startLinkSession();
}

function playDeck(deck, extra = {}) {
	Object.assign(player.deckStates[deck], {
		playing: true,
		anlz: { beatgrid: { source: 'rekordbox', beats: G120 } },
		pitch: 1,
		beat_sync_enabled: true,
		...extra
	});
}

describe('BEAT SYNC follows the Link session directly', () => {
	test('two BEAT SYNC followers stay within 5 ms while the master is trimmed at 4 Hz; no seek, no tempo command', async (t) => {
		playDeck(1, { is_master: true });
		playDeck(2);
		playDeck(3);
		const t0 = ctxNow();
		// Master 3 ms behind and running 0.2% fast; deck 2 3 ms ahead running 0.15% slow;
		// deck 3 one whole beat ahead (+0.5 s) and 2 ms behind, running 0.1% fast.
		const engine = simEngine({
			1: { pos: t0 - 0.003, rate: 1.002 },
			2: { pos: t0 + 0.003, rate: 0.9985 },
			3: { pos: t0 + 0.5 - 0.002, rate: 1.001 }
		});
		world.wobbleMaster = true;
		await start(engine);
		let worst = { 1: 0, 2: 0, 3: 0 };
		const deadline = performance.now() + 5300; // > 20 polls at 4 Hz
		while (performance.now() < deadline) {
			for (const deck of [1, 2, 3])
				worst[deck] = Math.max(worst[deck], Math.abs(trueErrorMs(engine, deck)));
			assert.ok(session.linkSession.followers[2], 'deck 2 lock dropped');
			assert.ok(session.linkSession.followers[3], 'deck 3 lock dropped');
			await new Promise((r) => setTimeout(r, 25));
		}
		session.stopLinkSession();
		const masterTrims = trims.filter(([deck]) => deck === 1).length;
		t.diagnostic(
			`polls ${polls}, master trims ${masterTrims}, worst ms ${JSON.stringify(Object.fromEntries(Object.entries(worst).map(([d, w]) => [d, +w.toFixed(2)])))}`
		);
		assert.ok(polls >= 20, `polls ${polls}`);
		assert.ok(masterTrims >= 15, `the master must be trimmed throughout, got ${masterTrims}`);
		for (const deck of [2, 3])
			assert.ok(
				trims.some(([d]) => d === deck),
				`deck ${deck} was never bent`
			);
		for (const deck of [1, 2, 3])
			assert.ok(worst[deck] < 5, `deck ${deck} worst ${worst[deck].toFixed(2)} ms`);
		assert.deepEqual(
			dispatched,
			[],
			'no tempo command (setTempoRatio refuses a BEAT SYNC follower)'
		);
		assert.deepEqual(plays, [], 'no restart / seek');
	});

	test('control: without the Link follower lock the same drift leaves the 5 ms window', async () => {
		playDeck(1, { is_master: true });
		playDeck(2, { beat_sync_enabled: false });
		const t = ctxNow();
		const engine = simEngine({ 1: { pos: t }, 2: { pos: t - 0.003, rate: 0.9985 } });
		await start(engine);
		await new Promise((r) => setTimeout(r, 2000));
		const err = Math.abs(trueErrorMs(engine, 2));
		session.stopLinkSession();
		assert.ok(err > 5, `the simulation must drift without the lock, got ${err.toFixed(2)} ms`);
		assert.equal(
			trims.filter(([d]) => d === 2).length,
			0,
			'a deck with BEAT SYNC off is not touched'
		);
		assert.equal(session.linkSession.followers[2], undefined);
	});

	test('a whole-beat bar offset on a follower is reported per deck and kept', async () => {
		playDeck(1, { is_master: true });
		playDeck(2);
		const t = ctxNow();
		const engine = simEngine({ 1: { pos: t }, 2: { pos: t + 0.5 } });
		await start(engine);
		await new Promise((r) => setTimeout(r, 1100));
		const view = session.linkSession.followers[2];
		const masterBarOffset = session.linkSession.barOffsetBeats;
		const pos = engine.pos(2, ctxNow());
		session.stopLinkSession();
		assert.equal(view.barOffsetBeats, 1);
		assert.equal(view.lockState, 'locked');
		assert.ok(
			masterBarOffset === 0,
			`the master view is the master deck's own, got ${masterBarOffset}`
		);
		assert.equal(trims.filter(([d]) => d === 2).length, 0, 'on the beat a bar off: nothing walked');
		assert.ok(Math.abs(2 * pos - 2 * ctxNow() - 1) < 0.02, 'still one beat ahead');
	});

	test('a follower whose grid is not the session tempo gets its BASE by a tempo-only base write', async () => {
		playDeck(1, { is_master: true });
		playDeck(2, { anlz: { beatgrid: { source: 'rekordbox', beats: grid(126) } } });
		const t = ctxNow();
		const engine = simEngine({ 1: { pos: t }, 2: { pos: 0 } });
		await start(engine);
		session.stopLinkSession();
		assert.deepEqual(
			bases.find(([d]) => d === 2),
			[2, 120 / 126]
		);
		assert.equal(player.deckStates[2].pitch, 120 / 126, 'the base is what the deck shows');
		assert.deepEqual(dispatched, []);
	});

	test('a follower that cannot reach the session tempo inside its pitch range reports it and is not trimmed', async () => {
		playDeck(1, { is_master: true });
		playDeck(2, { anlz: { beatgrid: { source: 'rekordbox', beats: grid(140) } } });
		player.pitchRanges[2] = 8;
		const t = ctxNow();
		const engine = simEngine({ 1: { pos: t }, 2: { pos: 0 } });
		await start(engine);
		// BSYNC-01: reported on the deck's own view (badge + mirror), never written to the fader.
		assert.equal(session.linkSession.followers[2]?.lockState, 'out_of_range');
		assert.match(session.linkSession.followers[2]?.rangeNote ?? '', /deck 2 .*8%/);
		session.stopLinkSession();
		assert.equal(trims.filter(([d]) => d === 2).length, 0);
	});
});

// Rehearsal round 1, fix run 1 (Sat 10 Oct 2026): the page's Link poll stopped completing
// for 30-70 s, so NOTHING was held. One deck's schedule must never stop the others.
test('one deck whose schedule never returns does not stop the master or the other follower', async (t) => {
	playDeck(1, { is_master: true });
	playDeck(2);
	playDeck(3);
	const t0 = ctxNow();
	const engine = simEngine({
		1: { pos: t0 - 0.003, rate: 1.002 },
		2: { pos: t0 + 0.003, rate: 0.9985 },
		3: { pos: t0 + 0.004, hang: true }
	});
	world.wobbleMaster = true;
	await start(engine);
	let worst2 = 0;
	let worst1 = 0;
	const deadline = performance.now() + 3200;
	while (performance.now() < deadline) {
		worst1 = Math.max(worst1, Math.abs(trueErrorMs(engine, 1)));
		worst2 = Math.max(worst2, Math.abs(trueErrorMs(engine, 2)));
		await new Promise((r) => setTimeout(r, 25));
	}
	const pollsSeen = polls;
	const lastError = session.linkSession.lastError;
	const diagnostics = session.linkHoldDiagnostics();
	session.stopLinkSession();
	const masterTrims = trims.filter(([d]) => d === 1).length;
	const hung = trims.filter(([d]) => d === 3);
	t.diagnostic(
		`polls ${pollsSeen}, master trims ${masterTrims}, deck 3 sends ${hung.length}, worst master ${worst1.toFixed(2)} deck 2 ${worst2.toFixed(2)} ms`
	);
	assert.ok(pollsSeen >= 10, `the poll kept running: ${pollsSeen}`);
	assert.ok(masterTrims >= 8, `the master kept being held: ${masterTrims} trims`);
	assert.ok(worst2 < 5, `deck 2 held: worst ${worst2.toFixed(2)} ms`);
	assert.equal(
		hung.length,
		1,
		'the stuck deck is not sent a second schedule while the first is in flight'
	);
	assert.match(lastError ?? '', /deck 3 .*trim.*not returned/);
	assert.equal(diagnostics[3]?.stage, 'trim');
	assert.ok(diagnostics[3].inFlightMs > 2000, JSON.stringify(diagnostics));
});

test('a hold that fails after its poll stopped waiting is still reported', async () => {
	playDeck(1, { is_master: true });
	playDeck(2);
	const t0 = ctxNow();
	const engine = simEngine({ 1: { pos: t0 }, 2: { pos: t0 + 0.006, failAfterMs: 700 } });
	await start(engine);
	const seen = [];
	const deadline = performance.now() + 2500;
	while (performance.now() < deadline) {
		seen.push(session.linkSession.lastError);
		await new Promise((r) => setTimeout(r, 25));
	}
	session.stopLinkSession();
	assert.ok(
		seen.some((e) => /deck 2: schedule refused by the engine/.test(e ?? '')),
		`never reported: ${[...new Set(seen)].join(' | ')}`
	);
});

test('a slow or silent Link clock read never stops the holds; the reason is shown', async (t) => {
	playDeck(1, { is_master: true });
	playDeck(2);
	const t0 = ctxNow();
	const engine = simEngine({ 1: { pos: t0, rate: 1.002 }, 2: { pos: t0, rate: 0.998 } });
	await start(engine);
	world.clockSlowUntil = performance.now() + 3000;
	const trimsBefore = trims.length;
	let worst = 0;
	const deadline = performance.now() + 2900;
	while (performance.now() < deadline) {
		worst = Math.max(worst, Math.abs(trueErrorMs(engine, 1)), Math.abs(trueErrorMs(engine, 2)));
		await new Promise((r) => setTimeout(r, 25));
	}
	const trimsDuring = trims.length - trimsBefore;
	t.diagnostic(`trims while the clock read hung ${trimsDuring}, worst ${worst.toFixed(2)} ms`);
	assert.ok(trimsDuring >= 2, `holds kept running: ${trimsDuring} trims`);
	const held = session.linkHoldDiagnostics();
	assert.ok(
		held[1].sinceLastHoldMs < 600 && held[2].sinceLastHoldMs < 600,
		`both decks held within the last poll period: ${JSON.stringify(held)}`
	);
	assert.ok(worst < 5, `both decks held within 5 ms: ${worst.toFixed(2)}`);
	assert.match(
		session.linkSession.lastError ?? '',
		/Link clock slow \([0-9.]+ s\): holding on the last session timeline/
	);
	assert.equal(
		session.linkSession.clockIssue,
		'slow',
		'LINKCLOCK-01: the drop policy reads the field, not the words'
	);
	// Silent (past the line, shortened for the test): still held on the last timeline, and said so.
	session._setLinkClockSilentMsForTests(4000);
	world.clockSlowUntil = performance.now() + 7000;
	await new Promise((r) => setTimeout(r, 6000));
	const silent = session.linkSession.lastError;
	const silentIssue = session.linkSession.clockIssue;
	let worstSilent = 0;
	const trimsBeforeSilent = trims.length;
	const end = performance.now() + 900;
	while (performance.now() < end) {
		worstSilent = Math.max(
			worstSilent,
			Math.abs(trueErrorMs(engine, 1)),
			Math.abs(trueErrorMs(engine, 2))
		);
		await new Promise((r) => setTimeout(r, 25));
	}
	const heldSilent = session.linkHoldDiagnostics();
	session.stopLinkSession();
	session._setLinkClockSilentMsForTests(30_000);
	assert.match(
		silent ?? '',
		/^Link clock has not answered for [0-9.]+ s: holding on the last session timeline$/
	);
	assert.equal(silentIssue, 'silent', 'LINKCLOCK-01: silent as a field');
	assert.equal(session.linkSession.clockIssue, null, 'a stop clears it');
	assert.ok(worstSilent < 5, `still held while the clock is silent: ${worstSilent.toFixed(2)} ms`);
	assert.ok(
		heldSilent[1].sinceLastHoldMs < 600,
		`master still held: ${JSON.stringify(heldSilent)}`
	);
	t.diagnostic(`trims while silent ${trims.length - trimsBeforeSilent}`);
});

test('a clock read that outlives its session writes nothing after the stop', async () => {
	playDeck(1, { is_master: true });
	await start(simEngine({ 1: { pos: ctxNow() } }));
	world.clockSlowUntil = performance.now() + 900;
	await new Promise((r) => setTimeout(r, 300)); // a poll is now waiting on the slow read
	session.stopLinkSession();
	await new Promise((r) => setTimeout(r, 1000)); // the read comes back
	assert.equal(session.linkSession.enabled, false);
	assert.equal(session.linkSession.connected, false);
	assert.equal(session.linkSession.bpm, null);
});

// NUDGE-09 x LINK-17: drag-to-bend on a BEAT SYNC follower moves that deck's own held phase.
test('a drag nudge on a held follower moves its own held phase, not the master', async () => {
	// Driven clock (issue #16954): a 2.5 s sleep on a loaded runner starved the 4 Hz lock.
	const clock = driveClock();
	try {
		playDeck(1, { is_master: true, stable_id: 'm' });
		playDeck(2, { stable_id: 'f' });
		const t = ctxNow();
		const engine = simEngine({ 1: { pos: t }, 2: { pos: t } });
		await clock.settle(start(engine));
		assert.equal(session.linkHoldsDeck(2), true, 'the follower is held by Link');
		assert.equal(session.linkHoldsDeck(3), false, 'control: an idle deck is not');
		assert.equal(session.nudgeLinkOffset(2, 8), true);
		// The quiet lock settles near +6.1 ms by 3 s and holds there; at 2.5 s, where the old
		// sleep read it, it was still walking (5.5 ms), so a slow runner read under 5.
		await clock.advance(3000);
		const walked = trueErrorMs(engine, 2);
		await clock.advance(1000);
		const follower = trueErrorMs(engine, 2);
		const master = trueErrorMs(engine, 1);
		session.stopLinkSession();
		assert.ok(
			Math.abs(follower - 8) < 3,
			`follower walked to +8 ms and held, got ${follower.toFixed(2)}`
		);
		assert.ok(Math.abs(follower - walked) < 0.1, `held, not still walking: ${walked} then ${follower}`);
		assert.ok(Math.abs(master) < 3, `master untouched, got ${master.toFixed(2)}`);
	} finally {
		session.stopLinkSession();
		clock.restore();
	}
});

// JOGWHEEL-02 x LINK-17: a jog drag on a Link-held deck is chased, not metered.
test('a held jog drag on a Link-locked follower is chased at once, and release returns it to the quiet lock', async (t) => {
	assert.equal(
		chase.chaseConsumer('link'),
		true,
		'the Link hold takes the whole offset (the router does not meter it at 0.3%)'
	);
	playDeck(1, { is_master: true, stable_id: 'm' });
	playDeck(2, { stable_id: 'f' });
	const t0 = ctxNow();
	const engine = simEngine({ 1: { pos: t0 }, 2: { pos: t0 } });
	await start(engine);
	// The drag: the whole 12 ms (inside the 15 ms fine line, so the quiet lock would take 4 s) lands on the held offset, and the hand stays on the wheel 1 s.
	const grabAt = performance.now();
	assert.equal(session.nudgeLinkOffset(2, 12), true);
	const handOn = setInterval(() => chase.noteUserNudge(2, performance.now()), 100);
	let reachedAt = null;
	while (performance.now() - grabAt < 1000) {
		if (reachedAt === null && Math.abs(trueErrorMs(engine, 2) - 12) < 3)
			reachedAt = performance.now() - grabAt;
		await new Promise((r) => setTimeout(r, 20));
	}
	clearInterval(handOn);
	const chaseTrims = trims.filter(([d]) => d === 2).map(([, r]) => r);
	const biggestBend = Math.max(...chaseTrims.map((r) => Math.abs(r / 1 - 1)));
	t.diagnostic(
		`on target after ${reachedAt?.toFixed(0)} ms, biggest bend ${(biggestBend * 100).toFixed(2)}%`
	);
	assert.ok(
		reachedAt !== null && reachedAt < 1000,
		`the chase lands the 12 ms within 1 s: ${reachedAt}`
	);
	assert.ok(
		biggestBend > 0.003 + 1e-9,
		`faster than the quiet 0.3% trim: ${(biggestBend * 100).toFixed(2)}%`
	);
	// Release: after the chase window the lock is back to its quiet trims around the held phase.
	await new Promise((r) => setTimeout(r, chase.NUDGE_CHASE.HOLD_AFTER_NUDGE_MS + 300));
	assert.equal(chase.chaseActive(2, performance.now()), false);
	const before = trims.length;
	// The deck now sits on +12 ms; knock it 6 ms off and watch the quiet lock.
	const s2 = sim[2];
	const tk = ctxNow();
	s2.anchorPos = engine.pos(2, tk) + 0.006;
	s2.anchorT = tk;
	await new Promise((r) => setTimeout(r, 900));
	const quiet = trims
		.slice(before)
		.filter(([d]) => d === 2)
		.map(([, r]) => Math.abs(r - 1));
	session.stopLinkSession();
	assert.ok(quiet.length > 0, 'the normal lock is still holding the deck');
	assert.ok(
		Math.max(...quiet) <= 0.003 + 1e-9,
		`released: back to the quiet trim cap, got ${(Math.max(...quiet) * 100).toFixed(2)}%`
	);
});

test('the engine is told exactly while the Link session runs', async () => {
	playDeck(1, { is_master: true });
	assert.equal(owner.linkLocksBeatSync(), false, 'not running: the master chain stays (control)');
	await start(simEngine({ 1: { pos: ctxNow() } }));
	assert.equal(owner.linkLocksBeatSync(), true);
	session.stopLinkSession();
	assert.equal(owner.linkLocksBeatSync(), false, 'stopped: the master chain is back');
});
