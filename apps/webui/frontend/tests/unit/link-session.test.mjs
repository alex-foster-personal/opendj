// requirement: LINK-14
// requirement: LINK-15
// requirement: LINK-16
// [if] FOLLOWING and the session tempo differs from the master deck [then] the deck gets a tempo command to the session tempo
// [if] FOLLOWING and the deck is 10 ms behind the session bar phase [then] a speed-up trim is scheduled, not a seek
// [if] ON AIR and the session timeline jumps (another peer) [then] the role drops to FOLLOWING with the reason
// [if] ON AIR and a peer changes the session tempo [then] the deck follows it and a notice names the tempo
// [if] a FOLLOWING deck carrying a phase trim takes over [then] the session tempo does not move (within 0.01 BPM) [else the trim becomes a tempo step on every Mac]
// [if] the clock route says Carabiner has not reported yet [then] the lock reads searching with no error
// [if] a deck is armed [then] it is started so its next downbeat lands on the next session bar
// requirement: LINK-100
// requirement: LINK-101
// [if] the page reloads while the engine is joined ON AIR [then] it comes back ON AIR with the holds armed and writes nothing to the engine
// [if] the page reloads while the engine is joined FOLLOWING [then] it stays FOLLOWING
// [if] the engine is not joined [then] a reload stays unlinked
// [if] the /performance route tears Link down [then] the session timer stops before the engine detaches, and a remount resumes it (#16199)
// requirement: PLAY-29
// [if] AutoPlay starts a deck cued mid-bar under Link [then] its bar 1 (not just a beat) lands on a session bar
// [if] the started deck is a BEAT SYNC deck ON AIR [then] it starts at the session tempo (Link holds it), not the fader's
// [if] the Link session cannot place the start [then] the awaited start rejects with the reason
// [if] a 70 BPM track meets a 140 BPM session [then] it starts on the Link bar at half time (Beat Sync's fold), not refused
// [if] AutoPlay starts on the Link bar [then] the play goes through its dispatcher (the command queue), never engine.play
// requirement: LINK-102
// [if] ON AIR and the master deck changes to a deck a bar off the session [then] the session bar is re-anchored on it once
// [if] the same master keeps playing [then] the session is never re-anchored again (no jump every beat)
// [if] FOLLOWING a peer and the master changes [then] nothing is written and the bar offset is reported
// [if] no peers and the session starts [then] the first master is anchored; a reload adopts it and writes nothing
// requirement: LINK-118
// [if] the engine publishes link.changed [then] the clock is re-read at once and a FOLLOWING deck takes the new tempo, not at the next 250 ms poll
// [if] link.changed arrives during a clock read [then] exactly one re-read follows it, never a concurrent or a second one
// [if] the bus resyncs [then] the clock is re-read too; with no session running nothing is read
// requirement: B2BSLO-05
// [if] the continuity recorder is not running while the clock warms up [then] a warm-up gap is never recorded
// [if] a tempo POST commits but its answer is lost [then] the proposal is still recorded
// requirement: LINK-108
// requirement: LINK-113
// [if] the MASTER deck plays one beat ahead of the Link bar [then] the lane grid anchor is its phrase start (15), source master
// [if] no MASTER deck plays on a grid [then] the lane grid is the Link count, source link
// [if] FOLLOWING an ON AIR peer with a MASTER [then] its grid, mapped onto this count; an older claim without source is ignored
// [if] a Link bar start runs while the lane bar is a beat past the Link bar [then] the downbeat lands on the lane bar
// [if] a BEAT SYNC follower sits on the MASTER's bars [then] it reads no bar offset
// requirement: LINK-114
// [if] FOLLOWING, a BAR-mode MASTER a whole beat off the Link bar [then] one phase-keeping beat jump puts it on the bar
// [if] the deck is in BEAT mode [then] the offset is reported and never jumped
// [if] the grid's first downbeat is at index 1, 2 or 3 [then] the bar phase reads 0 when the downbeat is on the bar
// [if] the re-anchor POST never answers [then] locked_deck still follows MASTER and the hang is visible
// requirement: BSYNC-01
// [if] FOLLOWING and the session tempo is out of the deck's pitch range even at half or double time [then] no tempo command, no throw: the deck reads out_of_range with the reason [else a raw RangeError banner]
// [if] ON AIR and a peer moves the tempo out of the deck's range [then] nothing is dispatched and the notice says why
// [if] a deck in the default sync mode is beat-jumped 1, 4 or 8 beats while Link holds it [then] the jump is kept (no placement jump) and the bar offset is reported
// requirement: LINK-115
// [if] an armed deck has no beat grid [then] its grid is asked for and it starts on the bar once the grid lands inside one bar
// [if] the grid does not land within one bar [then] it plays now, unsynced, with the reason shown and recorded [else a silent indefinite wait]
// [if] a start is scheduled but the deck never moves (stalled audio clock) [then] it plays now with the reason by the bound
// [if] the Link clock has not answered (frozen beat) [then] the arm plays now with "Link clock not moving"
// [if] peers go 0 -> 1 mid-session [then] the next arm starts on the bar (clock playing null throughout)
// [if] Carabiner restarts mid-session [then] an arm during the outage plays now with the reason, and one after it starts on the bar
// [if] the session timeline jumps backwards right after arming [then] the deck still starts within the bound
// [if] an armed deck is Shift+clicked [then] it plays now (no toast) [else it only cancelled]
// [if] a press is cancelled while its tempo is being set [then] the deck is never started
// [if] placing the start hangs [then] it plays now by the bound; a slow (300 ms) placement inside it is still on the bar
// [if] a Link trim release fails in the background [then] it is an error toast, not only lastError
import assert from 'node:assert/strict';
import { afterEach, before, beforeEach, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const BASE = 'http://127.0.0.1:9';
const OFFSET_US = 5e9; // Link host time = page ms * 1000 + 5e9 in this fake world
let ui, session;
let stores;
let continuity;
let peer;
let player;
let bus;
let lazy;
let features;

before(async () => {
	({ session, ui, player, continuity, peer, stores, bus, lazy, features } =
		await loadTypeScriptModule('tests/unit/fixtures/link-session-entry.ts', { viteApiBase: BASE }));
});

const beats = Array.from({ length: 2000 }, (_, i) => ({ n: (i % 4) + 1, bpm: 120, t: i * 0.5 }));
const linkNow = () => Math.round(performance.now() * 1000 + OFFSET_US);

let world;
let calls;
let dispatched;
let trims;
let releases;
let plays;
let jumps;

function json(value, status = 200) {
	return new Response(JSON.stringify(value), {
		status,
		headers: { 'content-type': 'application/json' }
	});
}

function clockBody() {
	const now = linkNow();
	const beat = ((now - world.startUs) * world.bpm) / 60e6;
	return {
		enabled: world.enabled ?? true,
		connected: true,
		peers: world.peers,
		bpm: world.bpm,
		quantum: 4,
		link_now_us: now,
		start_us: world.startUs,
		beat,
		phase: ((beat % 4) + 4) % 4,
		playing: null,
		role: world.role,
		// LINKROLE-01: the engine owns the take-over number, the reason and its own id.
		took_seq: world.tookSeq ?? null,
		role_reason: world.roleReason ?? null,
		engine_id: world.engineId ?? 'e-local',
		// LINKLANE-01: the engine names whose grid the lane draws.
		lane_lead: world.laneLead ?? null,
		carabiner: '127.0.0.1:17000',
		error: null
	};
}

globalThis.fetch = async (request) => {
	const url = new URL(request.url);
	const body = request.method === 'POST' ? await request.json().catch(() => null) : null;
	calls.push([request.method, url.pathname, body]);
	if (url.pathname === '/api/v1/link/clock/ping') {
		if (world.pingGate) await world.pingGate;
		if (world.pingFails) return json({ detail: 'Carabiner silent' }, 503);
		return json({ link_now_us: linkNow() });
	}
	if (url.pathname === '/api/v1/link/clock') {
		world.clockReads = (world.clockReads ?? 0) + 1;
		world.clockInFlight = (world.clockInFlight ?? 0) + 1;
		world.clockMaxInFlight = Math.max(world.clockMaxInFlight ?? 0, world.clockInFlight);
		try {
			if (world.clockGate) await world.clockGate;
		} finally {
			world.clockInFlight -= 1;
		}
		if (world.clockDown)
			return json({ detail: 'Carabiner on 127.0.0.1:17000 is not answering' }, 503);
		if (world.notReported)
			return json({ detail: 'Carabiner on 127.0.0.1:17000 has not reported the session yet' }, 503);
		return json(clockBody());
	}
	if (url.pathname === '/api/v1/link/role') {
		// LINKROLE-01, the engine's half as the fake world plays it: ON AIR is numbered, FOLLOWING keeps a reason.
		// LINKROLE-03: a reported timeline jump is kept ON AIR while the live partner follows.
		if (body.cause === 'timeline_jump' && world.partnerFollowing) return json(clockBody());
		world.role = body.role;
		world.tookSeq = body.role === 'on_air' ? (world.peerSeqSeen ?? 0) + 1 : null;
		world.roleReason = body.role === 'on_air' ? null : (body.reason ?? null);
		return json(clockBody());
	}
	if (url.pathname === '/api/v1/link/tempo') {
		world.bpm = body.bpm;
		if (world.tempoAnswerLost)
			return json({ detail: 'answer lost after the tempo committed' }, 503);
		return json({
			enabled: true,
			connected: true,
			peers: world.peers,
			bpm: world.bpm,
			beat: 0,
			carabiner: 'x',
			error: null
		});
	}
	if (url.pathname === '/api/v1/link/beat') {
		if (world.beatGate) await world.beatGate;
		world.startUs = body.at_link_us - (body.beat * 60e6) / world.bpm;
		world.forced = body.force;
		return json(clockBody());
	}
	if (url.pathname === '/api/v1/link/continuity/samples')
		return json({ accepted: body.samples.length, seq_head: 0 }, 202);
	return json({ detail: 'unrouted' }, 404);
};

/** Deck 1 plays the 120 BPM grid; `deltaSec` puts it ahead (+) or behind (-) the session.
 * A `{ deck: seconds }` map sets each deck apart (missing decks: 0). */
function engine(deltaSec) {
	// LINK-114: a beat jump moves the deck by whole beats of the 120 BPM grid (0.5 s each).
	const jumped = {};
	const deltaOf = (deck) =>
		(typeof deltaSec === 'number' ? deltaSec : (deltaSec[deck] ?? 0)) + (jumped[deck] ?? 0);
	return {
		contextNow: () => performance.now() / 1000,
		outputTimestamp: () => {
			const p = performance.now();
			return { contextTime: p / 1000, performanceTime: p };
		},
		// Session beat at ctx t is 2t (startUs = OFFSET_US); the deck plays at 2 beats/s too.
		positionSec: (deck, t) => t + deltaOf(deck),
		// TEMPO-OFFSET-01: a trim is the deck's Link offset; st.pitch (the base) never moves with it.
		trimTempo: async (deck, ratio) => {
			trims.push([deck, ratio]);
		},
		setBaseTempo: async (deck, ratio) => {
			player.deckStates[deck].pitch = ratio;
		},
		releaseTrim: async (deck) => {
			releases.push(deck);
		},
		transportLeadSec: () => 0.02,
		play: async (deck, at) => plays.push([deck, at]),
		pause: async () => {},
		beatJump: async (deck, beats) => {
			jumps.push([deck, beats]);
			jumped[deck] = (jumped[deck] ?? 0) + beats * 0.5;
		}
	};
}

beforeEach(() => {
	session.stopLinkSession();
	world = { peers: 1, bpm: 120, startUs: OFFSET_US, role: 'following', notReported: false };
	calls = [];
	dispatched = [];
	trims = [];
	releases = [];
	plays = [];
	jumps = [];
	for (const deck of [1, 2, 3, 4])
		Object.assign(player.deckStates[deck], {
			is_master: false,
			playing: false,
			anlz: null,
			pitch: 1,
			position_ms: 0,
			sync_mode: 'bar'
		});
	Object.assign(player.deckStates[1], {
		is_master: true,
		playing: true,
		anlz: { beatgrid: { beats } },
		pitch: 1
	});
});

async function start(deltaSec) {
	session.installLinkSession(engine(deltaSec), async (command) => {
		dispatched.push(command);
		player.deckStates[command.deck].pitch = command.ratio;
	});
	await session.startLinkSession();
}

describe('FOLLOWING', () => {
	test('a session tempo the deck does not have is set by a tempo command', async () => {
		world.bpm = 128;
		await start(0);
		assert.deepEqual(dispatched, [{ type: 'tempo', deck: 1, ratio: 128 / 120 }]);
		assert.equal(session.linkSession.lockState, 'locking');
		assert.match(session.linkTempoLockReason(1), /FOLLOWING/);
		session.stopLinkSession();
	});

	test('10 ms behind: a speed-up trim, bounded, no tempo command', async () => {
		await start(-0.01);
		assert.deepEqual(dispatched, []);
		assert.equal(trims.length, 1);
		assert.ok(trims[0][1] > 1 && trims[0][1] <= 1.02, String(trims[0][1]));
		assert.ok(
			Math.abs(session.linkSession.phaseErrorMs + 10) < 3,
			String(session.linkSession.phaseErrorMs)
		);
		session.stopLinkSession();
	});

	test('in phase: locked, nothing sent (control for the trim above)', async () => {
		await start(0);
		assert.deepEqual(trims, []);
		assert.equal(session.linkSession.lockState, 'locked');
		assert.equal(session.linkQuantizedPlayDefault(), true);
		session.stopLinkSession();
	});

	// WP8 P1-3: if a deck one beat off its bar gets a 2% walk then broken (it undoes a beat-jump).
	test('BEAT mode, exactly one beat off the bar: locked, no trim, the bar offset is reported', async () => {
		player.deckStates[1].sync_mode = 'beat'; // BAR mode is placed on the bar instead (LINK-114)
		await start(0.5);
		assert.deepEqual(trims, []);
		assert.equal(session.linkSession.lockState, 'locked');
		assert.equal(session.linkSession.barOffsetBeats, 1);
		session.stopLinkSession();
		assert.equal(session.linkSession.barOffsetBeats, null);
	});

	test('a beat ahead but 10 ms short: the 10 ms is trimmed gently, the beat is not walked', async () => {
		// Deck 0.98 beats ahead (positive offset keeps the deck on its grid from the first poll):
		// beat phase -10 ms (behind), bar +1.
		await start(0.49);
		assert.equal(trims.length, 1);
		assert.ok(
			trims[0][1] > 1 && trims[0][1] < 1.005,
			`fine trim, not the 2% coarse walk: ${trims[0][1]}`
		);
		assert.ok(
			Math.abs(session.linkSession.phaseErrorMs + 10) < 3,
			String(session.linkSession.phaseErrorMs)
		);
		assert.equal(session.linkSession.barOffsetBeats, 1);
		session.stopLinkSession();
	});

	test('Carabiner not reported yet reads searching, without an error', async () => {
		world.notReported = true;
		await start(0);
		assert.equal(session.linkSession.lockState, 'searching');
		assert.equal(session.linkSession.lastError, null);
		session.stopLinkSession();
	});
});

describe('LINK-100: a page reload re-attaches the session the engine still has', () => {
	/** Every Link write: anything but the clock reads, the offset pings a JOIN also sends, and the
	 * B2BSLO-05 continuity samples the page reports about itself (they change no Link state). */
	const engineWrites = () =>
		calls.filter(
			([method, path]) =>
				method !== 'GET' &&
				path !== '/api/v1/link/clock/ping' &&
				path !== '/api/v1/link/continuity/samples'
		);

	async function reload(deltaSec) {
		// A reloaded page: fresh store (FOLLOWING by default), nothing running.
		session.stopLinkSession();
		Object.assign(session.linkSession, { role: 'following', roleReason: null });
		session.installLinkSession(engine(deltaSec), async (command) => {
			dispatched.push(command);
			player.deckStates[command.deck].pitch = command.ratio;
		});
		calls = [];
		const attached = await session.resumeLinkSession();
		for (let i = 0; i < 3; i += 1) await session._pollLinkSessionForTests();
		return attached;
	}

	test('engine joined ON AIR: back ON AIR, holds armed, zero writes to the engine', async () => {
		world.role = 'on_air';
		assert.equal(await reload(0), true);
		assert.equal(session.linkSession.role, 'on_air');
		assert.equal(session.linkSession.enabled, true);
		assert.equal(
			session.linkSessionOwnsTempo(),
			true,
			'the session poll runs (link-tempo stands down)'
		);
		assert.equal(session.linkHoldsDeck(1), true, 'the master deck hold is armed');
		assert.deepEqual(
			engineWrites(),
			[],
			'no LINK enable, no role post, no tempo proposal, no timeline force'
		);
		assert.equal(world.forced, undefined, 'the timeline was not forced');
		assert.deepEqual(dispatched, [], 'the deck tempo did not move');
		assert.equal(
			session.linkTakeOverClaim().took_seq,
			null,
			'a reload does not stamp a new take-over'
		);
		session.stopLinkSession();
	});

	test('engine joined FOLLOWING: stays FOLLOWING, holds armed, zero writes', async () => {
		world.role = 'following';
		assert.equal(await reload(0), true);
		assert.equal(session.linkSession.role, 'following');
		assert.equal(session.linkHoldsDeck(1), true);
		assert.deepEqual(engineWrites(), []);
		assert.equal(world.role, 'following');
		session.stopLinkSession();
	});

	test('control: an engine not joined stays unlinked, and nothing runs', async () => {
		world.enabled = false;
		world.role = 'on_air';
		assert.equal(await reload(0), false);
		assert.equal(session.linkSession.enabled, false);
		assert.equal(
			session.linkSession.role,
			'following',
			'no role adopted from an engine that is not joined'
		);
		assert.equal(session.linkSessionOwnsTempo(), false);
		assert.deepEqual(
			calls.filter(([, path]) => path !== '/api/v1/link/clock'),
			[],
			'no pings, no writes'
		);
	});

	test('control: an explicit JOIN then take over still writes (the writes above are counted)', async () => {
		await start(-0.1);
		calls = [];
		await session.setLinkRole('on_air');
		assert.ok(
			engineWrites().some(([, path]) => path === '/api/v1/link/role'),
			'the role post is visible to engineWrites'
		);
		session.stopLinkSession();
	});
});

describe('ON AIR', () => {
	test('take over in phase uses a polite request; a later timeline jump drops to FOLLOWING with the reason', async () => {
		await start(0);
		await session.setLinkRole('on_air');
		assert.equal(world.forced, false, 'in phase: request-beat-at-time, not force');
		assert.equal(session.linkSession.role, 'on_air');
		// Wait out the self-force grace, then a peer moves the timeline by a beat and a half.
		await new Promise((r) => setTimeout(r, 2100));
		await session._pollLinkSessionForTests();
		world.startUs += 750_000;
		// The 4 Hz timer may be mid-poll (a manual poll then returns early): poll until settled.
		for (let i = 0; i < 3; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 20));
		}
		assert.equal(session.linkSession.role, 'following');
		assert.match(session.linkSession.roleReason, /timeline jumped -?1\.50 beats/);
		assert.equal(world.role, 'following');
		assert.match(
			world.roleReason ?? '',
			/timeline jumped/,
			'LINKROLE-01: the demotion tells the engine why'
		);
		session.stopLinkSession();
	});

	// Live Mon 12 Oct 2026 (demon-llama + the Air): the first Take over from FOLLOWING stepped the
	// session 0.19 to 1.16 BPM, because the deck's pitch at that instant carried a phase-hold trim.
	test('take over from FOLLOWING mid-trim proposes the session tempo, not the trimmed one', async () => {
		await start(-0.01);
		assert.ok(
			trims.length >= 1 && trims.at(-1)[1] > 1.0005,
			`precondition: the deck plays a trim (${JSON.stringify(trims)})`
		);
		assert.equal(
			player.deckStates[1].pitch,
			1,
			'TEMPO-OFFSET-01: the trim never reached the shown base'
		);
		await session.setLinkRole('on_air');
		for (let i = 0; i < 3; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 20));
		}
		const proposed = calls
			.filter(([, path]) => path === '/api/v1/link/tempo')
			.map(([, , body]) => body.bpm);
		for (const bpm of proposed)
			assert.ok(
				Math.abs(bpm - 120) < 0.01,
				`proposed ${bpm}, the session was 120: ${JSON.stringify(proposed)}`
			);
		assert.ok(Math.abs(world.bpm - 120) < 0.01, `session moved to ${world.bpm}`);
		assert.equal(session.linkSession.role, 'on_air');
		session.stopLinkSession();
	});

	// TEMPO-OFFSET-01: if a Link trim outlives the session (left riding on the deck's base) then broken.
	test('stopping the session drops every Link trim it left in force', async () => {
		await start(-0.01);
		assert.ok(trims.length >= 1, 'precondition: the hold trimmed');
		assert.deepEqual(releases, [], 'control: nothing released while the hold runs');
		session.stopLinkSession();
		assert.deepEqual(releases, [1]);
	});

	// WP8 P1-2: if a bar offset alone forces the timeline (skipping the peer's PA track) then broken.
	test('take over on the beat but a bar off sends a request, not a force', async () => {
		await start(0.5);
		await session.setLinkRole('on_air');
		assert.equal(world.forced, false);
		session.stopLinkSession();
	});

	test('take over out of phase forces the timeline', async () => {
		await start(-0.1);
		await session.setLinkRole('on_air');
		assert.equal(world.forced, true);
		session.stopLinkSession();
	});

	test('a peer tempo change is followed and named', async () => {
		await start(0);
		await session.setLinkRole('on_air');
		for (let i = 0; i < 3; i += 1) await session._pollLinkSessionForTests();
		dispatched = [];
		world.bpm = 126;
		world.startUs = OFFSET_US; // keep it simple: the peer's change keeps our phase origin
		await session._pollLinkSessionForTests();
		assert.deepEqual(dispatched, [{ type: 'tempo', deck: 1, ratio: 126 / 120 }]);
		assert.equal(session.linkSession.tempoNotice, 'Peer changed tempo to 126.00');
		assert.equal(session.linkSession.role, 'on_air');
		session.stopLinkSession();
	});
});

// LINKROLE-01 (audit #6646 move 1): the engine decides who is ON AIR; the page renders it.
describe('LINKROLE-01: the page renders the engine role and never runs the clash itself', () => {
	const postedRoles = () =>
		calls.filter(([method, path]) => method === 'POST' && path === '/api/v1/link/role');
	async function settle() {
		for (let i = 0; i < 3; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 20));
		}
	}

	test('the engine yields (a later take-over by the peer): the page follows with the engine reason and posts nothing', async () => {
		await start(0);
		await session.setLinkRole('on_air');
		const posts = postedRoles().length;
		world.role = 'following';
		world.tookSeq = null;
		world.roleReason =
			'Peter took over just after you, so Peter leads now. Take over again to lead.';
		await settle();
		assert.equal(session.linkSession.role, 'following');
		assert.equal(session.linkSession.roleReason, world.roleReason);
		assert.equal(postedRoles().length, posts, 'the page did not post a role of its own');
		session.stopLinkSession();
	});

	test('a peer claim that outranks this page is left to the engine: no page yield, no role post', async () => {
		await start(0);
		await session.setLinkRole('on_air');
		const posts = postedRoles().length;
		peer.peerDecks.answer = {
			machine: 'Peter',
			mirror_age_ms: 0,
			stale: false,
			master_deck: null,
			decks: [],
			link: { role: 'on_air', took_seq: 99, peer_id: 'a' }
		};
		peer.peerDecks.receivedAtMs = performance.now();
		peer.peerDecks.liveness = { live: true, age_ms: 0, max_age_ms: 3000 };
		peer.peerDecks.livenessAtMs = performance.now();
		await settle();
		assert.equal(
			session.linkSession.role,
			'on_air',
			'the engine still says ON AIR, so the page stays'
		);
		assert.equal(postedRoles().length, posts, 'no page-side yield was posted');
		peer.peerDecks.answer = null;
		session.stopLinkSession();
	});

	test('ON AIR set through the engine (CLI or agent): the page aligns and shows the engine number', async () => {
		await start(0);
		world.role = 'on_air';
		world.tookSeq = 7;
		await settle();
		assert.equal(session.linkSession.role, 'on_air');
		assert.equal(
			session.linkTakeOverClaim().took_seq,
			7,
			'the number is the engine one, never a page stamp'
		);
		assert.equal(session.linkTakeOverClaim().peer_id, 'e-local', 'the id is the engine one');
		session.stopLinkSession();
	});

	test('LINKROLE-03: a timeline jump the following partner did not cause keeps ON AIR (the engine decides)', async () => {
		world.partnerFollowing = true;
		await start(0);
		await session.setLinkRole('on_air');
		await new Promise((r) => setTimeout(r, 2100)); // past the self-force grace
		await settle();
		session._setLinkPollTimerForTests(false); // one poll at a time from here, so a flap cannot hide
		world.startUs += 750_000;
		await session._pollLinkSessionForTests();
		assert.equal(
			session.linkSession.role,
			'on_air',
			'right after the jump poll: never FOLLOWING, not even for a poll'
		);
		await session._pollLinkSessionForTests();
		session._setLinkPollTimerForTests(true);
		const jumps = calls.filter(
			([method, path, body]) =>
				method === 'POST' && path === '/api/v1/link/role' && body?.cause === 'timeline_jump'
		);
		assert.ok(jumps.length >= 1, 'the jump was reported to the engine');
		assert.equal(session.linkSession.role, 'on_air', 'the engine kept ON AIR, so the page did too');
		assert.equal(session.linkSession.roleReason, null);
		session.stopLinkSession();
	});

	test('the button take-over is numbered by the engine: one past the peer claim it saw', async () => {
		world.peerSeqSeen = 4;
		await start(0);
		await session.setLinkRole('on_air');
		assert.equal(session.linkTakeOverClaim().took_seq, 5);
		session.stopLinkSession();
	});
});

describe('proposeOwnLinkTempo (#6367 tempo nudge and ramp)', () => {
	test('ON AIR: our own proposal is not read as a peer move and the deck is not pulled back', async () => {
		await start(0);
		await session.setLinkRole('on_air');
		for (let i = 0; i < 3; i += 1) await session._pollLinkSessionForTests();
		calls = [];
		dispatched = [];
		session.linkSession.tempoNotice = null; // an earlier test's notice
		// A ramp step: the panel moves the deck, then proposes the same tempo as ours.
		player.deckStates[1].pitch = 121 / 120;
		await session.proposeOwnLinkTempo(121);
		for (let i = 0; i < 4; i += 1) await session._pollLinkSessionForTests();
		session.stopLinkSession();
		assert.equal(world.bpm, 121);
		assert.equal(session.linkSession.tempoNotice, null, 'not announced as a peer change');
		assert.deepEqual(
			dispatched,
			[],
			'the deck is not dragged to the session as if a peer moved it'
		);
		const proposals = calls
			.filter(([, path]) => path === '/api/v1/link/tempo')
			.map(([, , body]) => body.bpm);
		assert.deepEqual(proposals, [121], 'proposed once, never a different tempo back');
	});

	test('control: the same session change made by a peer IS read as a peer move', async () => {
		await start(0);
		await session.setLinkRole('on_air');
		for (let i = 0; i < 3; i += 1) await session._pollLinkSessionForTests();
		session.linkSession.tempoNotice = null;
		world.bpm = 121;
		await session._pollLinkSessionForTests();
		session.stopLinkSession();
		assert.equal(session.linkSession.tempoNotice, 'Peer changed tempo to 121.00');
	});

	test('refused while FOLLOWING or not joined, and for a bad tempo', async () => {
		await assert.rejects(session.proposeOwnLinkTempo(121), /not running/);
		await start(0);
		await assert.rejects(session.proposeOwnLinkTempo(121), /only ON AIR/);
		await assert.rejects(session.proposeOwnLinkTempo(0), /bpm must be > 0/);
		session.stopLinkSession();
		assert.equal(world.bpm, 120, 'a FOLLOWING laptop never moved the session');
	});
});

describe('quantized play', () => {
	test('the next downbeat lands on the next session bar', async () => {
		Object.assign(player.deckStates[1], { playing: false, is_master: false });
		Object.assign(player.deckStates[2], {
			playing: false,
			anlz: { beatgrid: { beats } },
			pitch: 1,
			position_ms: 10_000
		});
		await start(0);
		session.armQuantizedPlay(2);
		await new Promise((r) => setTimeout(r, 50));
		assert.equal(plays.length, 1, session.linkSession.lastError ?? 'no play');
		const [deck, at] = plays[0];
		assert.equal(deck, 2);
		// Deck cursor 10.0 s is a downbeat (index 20), so it starts AT a session bar: beat 2t is a multiple of 4.
		const sessionBeatAtStart = 2 * at;
		assert.ok(
			Math.abs(sessionBeatAtStart / 4 - Math.round(sessionBeatAtStart / 4)) < 1e-3,
			String(sessionBeatAtStart)
		);
		assert.ok(at > performance.now() / 1000, 'in the future');
		assert.equal(session.linkSession.armed.deck, 2);
		session.stopLinkSession();
	});
});

// NUDGE-09: a drag on the Link-held deck moves the HELD phase, writes no tempo itself,
// and Link's own trim walks the deck there.
describe('held nudge offset (NUDGE-09)', () => {
	test('in phase, then nudged +10 ms: the nudge writes nothing; the next poll speeds up toward it', async () => {
		await start(0);
		assert.deepEqual(trims, []);
		assert.equal(session.nudgeLinkOffset(1, 10), true);
		assert.deepEqual(trims, [], 'the nudge itself never writes tempo');
		assert.deepEqual(dispatched, []);
		assert.equal(session.linkHeldOffsetMs(1), 10);
		await session._pollLinkSessionForTests();
		assert.equal(trims.length, 1, 'Link trims toward the new phase');
		assert.ok(trims[0][1] > 1 && trims[0][1] <= 1.02, `speed-up trim ${trims[0][1]}`);
		assert.ok(
			Math.abs(session.linkSession.phaseErrorMs + 10) < 3,
			`held error ${session.linkSession.phaseErrorMs}`
		);
		assert.deepEqual(dispatched, [], 'never a tempo command, never a seek');
		session.stopLinkSession();
	});

	test('already 10 ms ahead with a +10 ms held offset: locked, no trim (it holds, never fights)', async () => {
		await start(0.01);
		assert.equal(trims.length, 1, 'control: without the offset the lock pulls a 10 ms lead back');
		assert.ok(trims[0][1] < 1);
		session.nudgeLinkOffset(1, 10);
		trims = [];
		await session._pollLinkSessionForTests();
		assert.ok(
			trims.every(([, r]) => r === 1),
			`no pull-back trim, got ${JSON.stringify(trims)}`
		);
		assert.equal(session.linkSession.lockState, 'locked');
		assert.ok(
			Math.abs(session.linkSession.phaseErrorMs) < 3,
			`held error ${session.linkSession.phaseErrorMs}`
		);
		session.stopLinkSession();
	});

	test('a deck the lock does not hold refuses the nudge; stop clears the offset', async () => {
		await start(0);
		assert.equal(session.nudgeLinkOffset(2, 5), false);
		assert.equal(session.linkHoldsDeck(1), true);
		session.nudgeLinkOffset(1, 5);
		session.stopLinkSession();
		assert.equal(session.linkHoldsDeck(1), false);
		assert.equal(session.linkHeldOffsetMs(1), 0);
	});
});

describe('link.changed push (LINK-118)', () => {
	let socket;
	let seq;
	const frame = (topic, payload = {}) =>
		socket.onmessage({
			data: JSON.stringify({ topic, seq: topic === 'hello' ? 0 : ++seq, ts: 'now', payload })
		});
	const settle = async () => {
		for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
	};

	beforeEach(() => {
		bus._resetForTests();
		seq = 0;
		bus.connect('ws://unit.test/api/v1/events', {
			socketFactory: () =>
				(socket = { onopen: null, onmessage: null, onclose: null, onerror: null, close() {} })
		});
		socket.onopen({});
		frame('hello', {
			contract_rev: 'r',
			engine_version: 'v',
			seq_start: 0,
			topics: ['link.changed']
		});
	});

	test('a link.changed frame re-reads the clock at once and the FOLLOWING deck takes the new tempo', async () => {
		await start(0);
		session._setLinkPollTimerForTests(false); // only the push may read the clock from here on
		dispatched = [];
		const before = world.clockReads;
		world.bpm = 128; // a peer moved the session tempo
		frame('link.changed', { changed: ['bpm'] });
		await settle();
		assert.equal(
			world.clockReads,
			before + 1,
			'if the push does not re-read the clock then broken (the deck waits for the poll)'
		);
		assert.deepEqual(
			dispatched,
			[{ type: 'tempo', deck: 1, ratio: 128 / 120 }],
			'the FOLLOWING deck took the new tempo'
		);
		session.stopLinkSession();
	});

	test('a frame during a clock read re-reads exactly once after it, never alongside it', async () => {
		await start(0);
		session._setLinkPollTimerForTests(false);
		const before = world.clockReads;
		world.clockMaxInFlight = 0;
		let open;
		world.clockGate = new Promise((resolve) => (open = resolve));
		frame('link.changed', { changed: ['bpm'] });
		await settle();
		frame('link.changed', { changed: ['start'] }); // both arrive while the first read is held
		frame('link.changed', { changed: ['bpm'] });
		await settle();
		assert.equal(world.clockReads, before + 1, 'held: no second read starts beside the first');
		world.clockGate = null;
		open();
		await settle();
		assert.equal(
			world.clockReads,
			before + 2,
			'if frames during a read are dropped (1) or each re-read (3) then broken'
		);
		assert.equal(
			world.clockMaxInFlight,
			1,
			'if two clock reads run at once (answers can land out of order) then broken'
		);
		session.stopLinkSession();
	});

	test('a resync re-reads the clock; with no session nothing is read (control)', async () => {
		await start(0);
		session._setLinkPollTimerForTests(false);
		const before = world.clockReads;
		socket.onmessage({ data: 'not json' }); // a malformed frame: the bus resyncs everyone
		await settle();
		assert.equal(
			world.clockReads,
			before + 1,
			'if a resync does not re-read the clock then broken'
		);
		session.stopLinkSession();
		const stopped = world.clockReads;
		frame('link.changed', { changed: ['bpm'] });
		await settle();
		assert.equal(world.clockReads, stopped, 'a stopped session reads nothing');
	});
});

describe('continuity recorder (B2BSLO-05)', () => {
	test('records from the start of warm-up, so a gap while the clock warms up is kept', async () => {
		let open;
		world.pingGate = new Promise((resolve) => (open = resolve));
		session.installLinkSession(engine(0), async () => {});
		const starting = session.startLinkSession();
		for (let i = 0; i < 50 && !calls.some(([, path]) => path === '/api/v1/link/clock/ping'); i += 1)
			await new Promise((r) => setTimeout(r, 0));
		assert.ok(
			calls.some(([, path]) => path === '/api/v1/link/clock/ping'),
			'warm-up has started'
		);
		assert.equal(continuity.linkContinuity.running, true, 'the recorder runs during warm-up');
		world.pingGate = null;
		open();
		await starting;
		assert.equal(continuity.linkContinuity.running, true);
		session.stopLinkSession();
		assert.equal(
			continuity.linkContinuity.running,
			false,
			'control: a stopped session records nothing'
		);
	});

	test('a warm-up that fails leaves no recorder running', async () => {
		world.pingFails = true;
		session.installLinkSession(engine(0), async () => {});
		await assert.rejects(session.startLinkSession());
		assert.equal(continuity.linkContinuity.running, false);
	});
});

describe('tempo proposals in the continuity record (B2BSLO-03)', () => {
	test('a proposal whose answer is lost is still recorded (it may have moved the session)', async () => {
		await start(0);
		await session.setLinkRole('on_air');
		for (let i = 0; i < 3; i += 1) await session._pollLinkSessionForTests();
		await continuity._flushLinkContinuityForTests(); // earlier samples out of the way
		calls = [];
		world.tempoAnswerLost = true;
		player.deckStates[1].pitch = 121 / 120;
		await assert.rejects(session.proposeOwnLinkTempo(121));
		assert.equal(world.bpm, 121, 'the session did move');
		await continuity._flushLinkContinuityForTests();
		session.stopLinkSession();
		const posted = calls
			.filter(([, path]) => path === '/api/v1/link/continuity/samples')
			.flatMap(([, , body]) => body.samples)
			.filter((sample) => sample.kind === 'tempo_proposed');
		assert.deepEqual(
			posted.map((sample) => sample.bpm),
			[121],
			'the proposal is in the record'
		);
	});
});

// PLAY-29 (the maintainer, Mon 12 Oct 2026: AutoPlay brought "Spring Girl" in half a bar out of phase under Link).
describe('AutoPlay bar start (PLAY-29)', () => {
	/** Deck 2 loaded and paused at `cursorSec` on the 120 BPM grid (a beat every 0.5 s, bar 1 every 2 s). */
	function cue(cursorSec, extra = {}) {
		Object.assign(player.deckStates[2], {
			// A trusted (rekordbox) grid, so BEAT SYNC is effective and Link holds the deck.
			playing: false,
			is_master: false,
			anlz: { beatgrid: { beats, source: 'rekordbox' } },
			pitch: 1,
			position_ms: cursorSec * 1000,
			beat_sync_enabled: true,
			...extra
		});
	}

	/** P2-11: AutoPlay's own dispatcher (the performance-command queue, origin autoplay-handoff).
	 * Tempo commands land in `dispatched` (and move the deck); plays in `queued`. */
	let queued;
	const queue = async (command) => {
		if (command.type === 'tempo') {
			dispatched.push(command);
			player.deckStates[command.deck].pitch = command.ratio;
		} else if (command.type === 'play') {
			queued.push(command);
		} else {
			throw new Error(`unexpected command ${JSON.stringify(command)}`);
		}
	};
	beforeEach(() => {
		queued = [];
	});
	/** The one play the start queued: [deck, at]. */
	function queuedPlay() {
		assert.equal(queued.length, 1, `one queued play, got ${JSON.stringify(queued)}`);
		const [command] = queued;
		assert.deepEqual(Object.keys(command).sort(), [
			'deck',
			'playing',
			'start_at_context_sec',
			'type'
		]);
		assert.equal(command.playing, true);
		return [command.deck, command.start_at_context_sec];
	}

	test('cued on beat 3: its bar 1 lands on a session bar, not merely on a beat', async () => {
		cue(11.0); // index 22, n = 3: the next downbeat (index 24) is 1.0 s of travel away
		await start(0);
		const plan = await session.startOnLinkBar(2, queue);
		const [deck, at] = queuedPlay();
		assert.equal(deck, 2);
		assert.equal(plan.atBeat % 4, 0, `lands on a bar boundary, got beat ${plan.atBeat}`);
		// Session beat at ctx t is 2t. The deck reaches its downbeat 1.0 s after it starts.
		const sessionBeatAtDownbeat = 2 * (at + 1.0);
		assert.ok(
			Math.abs(sessionBeatAtDownbeat - plan.atBeat) < 1e-3,
			`downbeat heard at session beat ${sessionBeatAtDownbeat}, planned ${plan.atBeat}`
		);
		// Control against a beat-only start: the cue itself sits two beats before a bar, not on one.
		const sessionBeatAtCue = 2 * at;
		assert.ok(
			Math.abs((((sessionBeatAtCue % 4) + 4) % 4) - 2) < 1e-3,
			`cue starts on session phase 2, got ${sessionBeatAtCue}`
		);
		assert.ok(at > performance.now() / 1000, 'in the future');
		const { deck: armedDeck, atBeat, stage } = session.linkSession.armed;
		assert.deepEqual(
			{ deck: armedDeck, atBeat, stage },
			{ deck: 2, atBeat: plan.atBeat, stage: 'scheduled' }
		);
		session.stopLinkSession();
	});

	test('a BEAT SYNC deck ON AIR starts at the session tempo; control: a free deck keeps its fader', async () => {
		await start(0);
		await session.setLinkRole('on_air');
		cue(10.0, { pitch: 1.03 });
		dispatched = [];
		await session.startOnLinkBar(2, queue);
		assert.deepEqual(
			dispatched,
			[{ type: 'tempo', deck: 2, ratio: 1 }],
			'Link holds a BEAT SYNC deck on the session tempo'
		);
		session.stopLinkSession();

		await start(0);
		await session.setLinkRole('on_air');
		cue(10.0, { pitch: 1.03, beat_sync_enabled: false });
		dispatched = [];
		await session.startOnLinkBar(2, queue);
		assert.deepEqual(dispatched, [], 'ON AIR, a free deck leads with its own tempo');
		session.stopLinkSession();
	});

	test('rejects with the reason: not joined, already playing, out of pitch range', async () => {
		cue(10.0);
		await assert.rejects(session.startOnLinkBar(2, queue), /live Link session/);
		await start(0);
		player.deckStates[2].playing = true;
		await assert.rejects(session.startOnLinkBar(2, queue), /already playing/);
		player.deckStates[2].playing = false;
		world.bpm = 150; // 150 / 120 = +25%: outside +-8%, and half (75) or double (300) time fits neither
		await session._pollLinkSessionForTests();
		await assert.rejects(session.startOnLinkBar(2, queue), /pitch range/);
		assert.deepEqual(plays, [], 'nothing was started on the engine');
		assert.deepEqual(queued, [], 'nothing was queued');
		session.stopLinkSession();
	});

	test('rejects when the session stops while the tempo is awaited, and nothing is played', async () => {
		cue(10.0);
		await start(0);
		await session.setLinkRole('on_air');
		const stopping = async (command) => {
			if (command.type === 'tempo') session.stopLinkSession();
			return queue(command);
		};
		await assert.rejects(session.startOnLinkBar(2, stopping), /session stopped/);
		assert.deepEqual(queued, [], 'no play was queued after the session stopped');
		assert.equal(session.linkSession.armed, null, 'the arm is cleared');
	});

	// P2-11: the start goes through AutoPlay's dispatcher (the performance-command queue), never
	// straight to the engine. if engine.play is called or no play is queued then broken.
	test('the start is a queued play command, never a direct engine play', async () => {
		cue(11.0);
		await start(0);
		await session.startOnLinkBar(2, queue);
		assert.deepEqual(plays, [], 'engine.play was called directly, bypassing the queue');
		const [deck, at] = queuedPlay();
		assert.equal(deck, 2);
		assert.ok(at > performance.now() / 1000, 'scheduled in the future');
		session.stopLinkSession();
	});

	// P1-2 (re-review Mon 12 Oct 2026): Link 140 vs a 70 BPM track threw "cannot reach the Link
	// session tempo" where Beat Sync folds to half time, and the set went silent.
	/** Deck 2 loaded and paused on a `bpm` grid at `cursorSec`, a trusted BEAT SYNC deck. */
	function cueGrid(bpm, cursorSec) {
		const beat = 60 / bpm;
		const grid = Array.from({ length: 2000 }, (_, i) => ({ n: (i % 4) + 1, bpm, t: i * beat }));
		cue(cursorSec, { anlz: { beatgrid: { beats: grid, source: 'rekordbox' } } });
		return grid;
	}

	for (const [trackBpm, sessionBpm, label] of [
		[70, 140, 'half'],
		[140, 70, 'double']
	]) {
		test(`a ${trackBpm} BPM track under a ${sessionBpm} BPM session starts on the Link bar at ${label} time`, async () => {
			world.bpm = sessionBpm;
			const grid = cueGrid(trackBpm, 0);
			player.deckStates[2].position_ms = grid[5].t * 1000; // beat 2 of bar 2: 3 beats of travel
			// No MASTER on the lane: the fake engine plays deck 1 at 120 BPM whatever tempo the hold
			// sends, so under this session its grid would slide (LINK-108 anchors bars on MASTER).
			player.deckStates[1].playing = false;
			await start(0);
			const plan = await session.startOnLinkBar(2, queue);
			const tempos = dispatched.filter((c) => c.deck === 2);
			assert.equal(tempos.length, 1, JSON.stringify(tempos));
			assert.ok(
				Math.abs(tempos[0].ratio - 1) < 1e-9,
				`the follow ratio is the folded 1, never the raw 2 or 0.5: ${tempos[0].ratio}`
			);
			const [, at] = queuedPlay();
			assert.equal(plan.atBeat % 4, 0, `lands on a bar boundary, got beat ${plan.atBeat}`);
			// Session beat at ctx t is t * bpm / 60. The deck plays its own grid at ratio 1.
			const travelSec = grid[8].t - grid[5].t;
			const sessionBeatAtDownbeat = ((at + travelSec) * sessionBpm) / 60;
			assert.ok(
				Math.abs(sessionBeatAtDownbeat - plan.atBeat) < 1e-3,
				`downbeat at session beat ${sessionBeatAtDownbeat}, planned ${plan.atBeat}`
			);
			session.stopLinkSession();
		});
	}

	test('control: an in-range ratio takes the raw session tempo through the Link bar, not a fold', async () => {
		world.bpm = 128;
		cueGrid(120, 0);
		player.deckStates[2].position_ms = 2500;
		await start(0);
		await session.startOnLinkBar(2, queue);
		assert.deepEqual(
			dispatched.filter((c) => c.deck === 2),
			[{ type: 'tempo', deck: 2, ratio: 128 / 120 }]
		);
		queuedPlay();
		session.stopLinkSession();
	});

	// The hold after the start must keep the fold: a FOLLOWING master at half time is in phase,
	// so nothing is sent. if the hold re-sends the raw 2x ratio then the started track is broken.
	test('FOLLOWING, a half-time master is held at its folded tempo and reads locked', async () => {
		world.bpm = 140;
		const half = Array.from({ length: 2000 }, (_, i) => ({
			n: (i % 4) + 1,
			bpm: 70,
			t: (i * 60) / 70
		}));
		// The fake engine plays position = t, i.e. the 70 BPM grid at ratio 1: deck beat k at session beat 2k.
		Object.assign(player.deckStates[1], { anlz: { beatgrid: { beats: half } }, pitch: 1 });
		await start(0);
		assert.deepEqual(dispatched, [], `no tempo command: ${JSON.stringify(dispatched)}`);
		assert.equal(session.linkSession.lockState, 'locked');
		assert.equal(session.linkSession.barOffsetBeats, 0);
		session.stopLinkSession();
	});

	test('linkBarStartReady is false until the session has a clock, true once it does', async () => {
		assert.equal(session.linkBarStartReady(), false);
		await start(0);
		assert.equal(session.linkBarStartReady(), true);
		session.stopLinkSession();
		assert.equal(session.linkBarStartReady(), false);
	});
});

// LINK-102: the session bar follows the master deck when the master CHANGES, once per change.
describe('master change re-anchors the bar (LINK-102)', () => {
	const beatPosts = () =>
		calls.filter(([method, path]) => method === 'POST' && path === '/api/v1/link/beat');

	/** Deck 1 is master in phase; deck 2 plays one beat ahead of its bar (0.5 s at 120 BPM).
	 * Not two: a half-bar offset sits on the [-2, 2) wrap boundary and reads +2 or -2 by jitter. */
	async function twoDecks() {
		Object.assign(player.deckStates[2], {
			playing: true,
			is_master: false,
			anlz: { beatgrid: { beats } },
			pitch: 1,
			beat_sync_enabled: false
		});
		await start({ 1: 0, 2: 0.5 });
	}

	function makeMaster(deck) {
		for (const id of [1, 2, 3, 4]) player.deckStates[id].is_master = id === deck;
	}

	async function polls(n) {
		for (let i = 0; i < n; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 5));
		}
	}

	test('ON AIR: the new master a beat off its bar re-anchors the session once, then never again', async () => {
		await twoDecks();
		await session.setLinkRole('on_air');
		await polls(3);
		calls = [];
		makeMaster(2);
		await polls(1);
		assert.equal(beatPosts().length, 1, 'one re-anchor on the change');
		assert.equal(
			beatPosts()[0][2].force,
			true,
			'a bar offset needs a force to move the session bar'
		);
		await polls(2);
		assert.equal(session.linkSession.lockedDeck, 2);
		assert.equal(session.linkSession.barOffsetBeats, 0, 'the new master is on the session bar');
		// The overshoot: re-anchoring on every hold would jump the session (and a commercial peer's audio).
		await polls(12);
		assert.equal(
			beatPosts().length,
			1,
			`still one re-anchor after 14 polls, got ${beatPosts().length}`
		);
		assert.equal(
			session.linkSession.role,
			'on_air',
			'our own force is not read as a peer taking the timeline'
		);
		session.stopLinkSession();
	});

	test('control: FOLLOWING a peer, a BEAT-mode master change writes nothing and reports the bar offset', async () => {
		player.deckStates[2].sync_mode = 'beat';
		await twoDecks();
		await polls(3);
		calls = [];
		makeMaster(2);
		await polls(4);
		assert.deepEqual(beatPosts(), [], 'never moves a session someone else leads');
		assert.equal(session.linkSession.lockedDeck, 2);
		assert.equal(session.linkSession.barOffsetBeats, 1, 'reported, not walked');
		assert.deepEqual(jumps, [], 'a BEAT-mode deck is never jumped');
		assert.notEqual(
			session.linkHoldTickHealth().last_bar_placement?.deck,
			2,
			'the BEAT-mode deck is never placed'
		);
		session.stopLinkSession();
	});

	// LINK-114, the silver repro (Mon 12 Oct 2026 23:38, "bar -1", "syncing to the second beat"):
	// FOLLOWING, a BAR-mode MASTER a whole beat off the Link bar used to stay there for the track.
	test('FOLLOWING a peer, a BAR-mode master a beat off the bar is jumped onto it once', async () => {
		await twoDecks();
		await polls(3);
		calls = [];
		makeMaster(2);
		await polls(4);
		assert.deepEqual(beatPosts(), [], 'the session is still not moved');
		assert.deepEqual(jumps, [[2, -1]], 'one phase-keeping jump of one beat back');
		const placed = session.linkHoldTickHealth().last_bar_placement;
		assert.deepEqual(
			{ deck: placed.deck, bar_offset_beats: placed.bar_offset_beats, jumped: placed.jumped },
			{ deck: 2, bar_offset_beats: 1, jumped: true },
			'agents see the jump'
		);
		assert.equal(session.linkSession.barOffsetBeats, 0, 'on the Link bar');
		await polls(6);
		assert.deepEqual(jumps, [[2, -1]], 'never again for this play');
		session.stopLinkSession();
	});

	test('no peers: the master change re-anchors with a polite request (nobody else is on the timeline)', async () => {
		world.peers = 0;
		await twoDecks();
		await polls(3);
		calls = [];
		makeMaster(2);
		await polls(3);
		assert.equal(beatPosts().length, 1);
		assert.equal(beatPosts()[0][2].force, false);
		assert.equal(session.linkSession.barOffsetBeats, 0);
		session.stopLinkSession();
	});

	test('no peers: the first master on JOIN is anchored (nobody shares the bar); a reload adopts it and writes nothing', async () => {
		world.peers = 0;
		calls = [];
		player.deckStates[1].sync_mode = 'beat'; // LINK-100 adoption, not LINK-114's bar placement
		await start(0.5); // deck 1 a beat off its bar
		await polls(2);
		assert.equal(beatPosts().length, 1, 'anchored once on JOIN');
		assert.equal(session.linkSession.barOffsetBeats, 0);
		// LINK-100: a reload re-attaches and adopts; the session bar is not touched.
		session.stopLinkSession();
		world.startUs -= 500_000; // the session bar moves a beat away from deck 1 again
		session.installLinkSession(engine(0.5), async () => {});
		calls = [];
		assert.equal(await session.resumeLinkSession(), true);
		await polls(3);
		assert.deepEqual(beatPosts(), [], 'a reload writes nothing');
		assert.equal(Math.abs(session.linkSession.barOffsetBeats), 1, 'and the offset is reported');
		session.stopLinkSession();
	});

	test('the first master of a session is adopted, never re-anchored (control for the change edge)', async () => {
		await twoDecks();
		await session.setLinkRole('on_air');
		calls = [];
		await polls(6);
		assert.deepEqual(beatPosts(), [], 'no master change, no write');
		session.stopLinkSession();
	});
});

// P2-10 (re-review Mon 12 Oct 2026): the playhead shows what the ROOM hears, master_delay_ms after
// the render clock (CUEOUT-14), so the phrase lines read the session beat at that same moment.
describe('linkHeardBeatAtPerfMs: the session beat the room hears now (P2-10)', () => {
	test('a room delay moves the beat back by exactly the delay; no delay is the timeline beat', async () => {
		await start(0);
		const now = performance.now();
		const heard = session.linkHeardBeatAtPerfMs(now, 100);
		const timeline = session.linkTimelineBeatAtPerfMs(now - 100);
		assert.ok(heard !== null && timeline !== null);
		assert.ok(
			Math.abs(heard - timeline) < 1e-9,
			`heard ${heard} vs timeline at now - 100 ms ${timeline}`
		);
		// Control: the delay is not a no-op. 100 ms at 120 BPM is 0.2 beats.
		assert.ok(Math.abs(session.linkTimelineBeatAtPerfMs(now) - heard - 0.2) < 1e-6);
		assert.equal(session.linkHeardBeatAtPerfMs(now, 0), session.linkTimelineBeatAtPerfMs(now));
		session.stopLinkSession();
		assert.equal(session.linkHeardBeatAtPerfMs(now, 100), null, 'no session, no beat');
	});
});

// LINK-108 / LINK-113 (the maintainer, Mon 12 Oct 2026 22:53: "surely red line should be downbeat of each and
// the numbers should match beatgrids?"): the lane, its numbers and every row's phrase lines follow
// the leading laptop's MASTER deck grid, mapped onto this laptop's raw Link count.
describe('lane grid on the MASTER deck (LINK-108, LINK-113)', () => {
	// A BEAT-mode MASTER keeps its bar offset (LINK-114 places only BAR-mode decks), which is the
	// case where the lane must follow a MASTER off the Link bar.
	beforeEach(() => {
		for (const deck of [1, 2, 3, 4]) player.deckStates[deck].sync_mode = 'beat';
	});
	const mod16 = (x) => x - 16 * Math.floor(x / 16);
	function peerAnswer(role, claim, peerId = 'p') {
		peer.peerDecks.answer = {
			machine: 'Peter',
			mirror_age_ms: 0,
			stale: false,
			master_deck: null,
			decks: [],
			link: { role, took_seq: 1, peer_id: peerId },
			link_phrase: claim
		};
		peer.peerDecks.receivedAtMs = performance.now();
		peer.peerDecks.liveness = { live: true, age_ms: 0, max_age_ms: 3000 };
		peer.peerDecks.livenessAtMs = peer.peerDecks.receivedAtMs;
		peer.peerDecks.rttMs = 0;
	}
	const grid = () => session.linkLaneGrid(performance.now());

	test('the MASTER one beat ahead of the Link bar: the anchor is its phrase start, 15, not a Link bar', async () => {
		peer.peerDecks.answer = null;
		await start({ 1: 0.5 }); // deck 1 one beat ahead: its phrase started a beat before Link's
		assert.deepEqual(grid(), { anchorBeat: 15, source: 'master', from: 'self' });
		// Control: in phase with the Link bar it is the Link bar (the old rule's only correct case).
		session.stopLinkSession();
		await start(0);
		assert.deepEqual(grid(), { anchorBeat: 0, source: 'master', from: 'self' });
		session.stopLinkSession();
	});

	test('a MASTER not yet at the session tempo is not on its grid: the Link count; control: at tempo it is', async () => {
		peer.peerDecks.answer = null;
		world.bpm = 126; // the 120 BPM master before its base follows (the fake engine never moves it)
		player.deckStates[1].pitch = 1;
		session.installLinkSession(engine({ 1: 0.5 }), async () => {});
		await session.startLinkSession();
		assert.equal(grid().source, 'link');
		player.deckStates[1].pitch = 1.05;
		assert.equal(session.linkLaneGrid(performance.now() + 1).source, 'master');
		session.stopLinkSession();
	});

	test('no MASTER playing: the Link count fallback, labelled link', async () => {
		peer.peerDecks.answer = null;
		player.deckStates[1].playing = false;
		await start(0);
		assert.deepEqual(grid(), { anchorBeat: 0, source: 'link', from: 'self' });
		session.stopLinkSession();
	});

	test('the engine names the peer as leader: its MASTER grid, mapped through its bar phase; controls', async () => {
		world.laneLead = 'peer';
		await start({ 1: 0.5 });
		const beat = session.linkTimelineBeatAtPerfMs(performance.now());
		// The peer's MASTER phrase starts at our beat 10 (bar phase 2): it is 10 beats behind ours.
		peerAnswer('on_air', {
			beat_in_phrase: mod16(beat - 10),
			bar_phase_beats: 2,
			source: 'master'
		});
		assert.deepEqual(grid(), { anchorBeat: 10, source: 'master', from: 'peer' });
		// Control: an ON AIR peer with no MASTER yields to this laptop's MASTER.
		peerAnswer('on_air', { beat_in_phrase: mod16(beat - 8), bar_phase_beats: 0, source: 'link' });
		assert.deepEqual(grid(), { anchorBeat: 15, source: 'master', from: 'self' });
		// Control: an older page's claim (no source, no bar phase) is no claim at all.
		peerAnswer('on_air', { beat_in_phrase: mod16(beat - 10) });
		assert.deepEqual(grid(), { anchorBeat: 15, source: 'master', from: 'self' });
		peer.peerDecks.answer = null;
		session.stopLinkSession();
	});

	test('an older page claim (no source, no bar phase) is ignored even when this laptop has no MASTER', async () => {
		player.deckStates[1].playing = false;
		await start(0);
		const beat = session.linkTimelineBeatAtPerfMs(performance.now());
		peerAnswer('on_air', { beat_in_phrase: mod16(beat - 8) });
		assert.deepEqual(grid(), { anchorBeat: 0, source: 'link', from: 'self' });
		peer.peerDecks.answer = null;
		session.stopLinkSession();
	});

	test('no MASTER on either laptop, the engine names the peer: its Link count, mapped', async () => {
		world.laneLead = 'peer';
		player.deckStates[1].playing = false;
		await start(0);
		const beat = session.linkTimelineBeatAtPerfMs(performance.now());
		peerAnswer('on_air', { beat_in_phrase: mod16(beat - 8), bar_phase_beats: 0, source: 'link' });
		assert.deepEqual(grid(), { anchorBeat: 8, source: 'link', from: 'peer' });
		peer.peerDecks.answer = null;
		session.stopLinkSession();
	});

	// requirement: LINKLANE-01
	test('the lane follows the engine verdict, never the peer role: self or no verdict keeps this laptop', async () => {
		for (const lead of ['self', null]) {
			world.laneLead = lead;
			await start({ 1: 0.5 });
			const beat = session.linkTimelineBeatAtPerfMs(performance.now());
			// The peer claims ON AIR with a MASTER, which the old page rule made the leader.
			peerAnswer('on_air', {
				beat_in_phrase: mod16(beat - 10),
				bar_phase_beats: 2,
				source: 'master'
			});
			assert.deepEqual(
				grid(),
				{ anchorBeat: 15, source: 'master', from: 'self' },
				`lane_lead ${lead}`
			);
			peer.peerDecks.answer = null;
			session.stopLinkSession();
		}
	});

	test('every laptop publishes its OWN grid, FOLLOWING included', async () => {
		peer.peerDecks.answer = null;
		await start({ 1: 0.5 });
		const now = performance.now();
		const claim = session.linkPhraseClaim(now);
		assert.ok(claim !== null, 'FOLLOWING publishes too');
		assert.equal(claim.source, 'master');
		assert.equal(claim.bar_phase_beats, 3);
		assert.ok(
			Math.abs(claim.beat_in_phrase - mod16(session.linkTimelineBeatAtPerfMs(now) - 15)) < 1e-6,
			JSON.stringify(claim)
		);
		// It stays its own: a peer's MASTER being chosen does not change what this laptop publishes.
		const beat = session.linkTimelineBeatAtPerfMs(performance.now());
		peerAnswer('on_air', {
			beat_in_phrase: mod16(beat - 10),
			bar_phase_beats: 2,
			source: 'master'
		});
		assert.equal(session.linkPhraseClaim(performance.now()).bar_phase_beats, 3);
		peer.peerDecks.answer = null;
		session.stopLinkSession();
		assert.equal(session.linkPhraseClaim(performance.now()), null, 'no session, no claim');
	});
});

// LINK-108 + PLAY-29: a Link bar start lands the deck's downbeat on the LANE's red line.
describe('bar start on the lane bar (LINK-108)', () => {
	// A BEAT-mode MASTER keeps its bar offset (LINK-114 places only BAR-mode decks), which is the
	// case where the lane must follow a MASTER off the Link bar.
	beforeEach(() => {
		for (const deck of [1, 2, 3, 4]) player.deckStates[deck].sync_mode = 'beat';
	});
	const queue = async (command) => {
		if (command.type === 'tempo') {
			dispatched.push(command);
			player.deckStates[command.deck].pitch = command.ratio;
		}
	};
	function cueDeck2(cursorSec) {
		Object.assign(player.deckStates[2], {
			playing: false,
			is_master: false,
			anlz: { beatgrid: { beats, source: 'rekordbox' } },
			pitch: 1,
			position_ms: cursorSec * 1000,
			beat_sync_enabled: true
		});
	}

	test('MASTER one beat ahead of the Link bar: the start lands on session phase 3, the lane bar', async () => {
		peer.peerDecks.answer = null;
		cueDeck2(11.0);
		await start({ 1: 0.5 });
		const plan = await session.startOnLinkBar(2, queue);
		assert.equal(((plan.atBeat % 4) + 4) % 4, 3, `atBeat ${plan.atBeat}`);
		session.stopLinkSession();
	});

	test('control: MASTER on the Link bar, the start lands on the Link bar', async () => {
		peer.peerDecks.answer = null;
		cueDeck2(11.0);
		await start(0);
		const plan = await session.startOnLinkBar(2, queue);
		assert.equal(plan.atBeat % 4, 0, `atBeat ${plan.atBeat}`);
		session.stopLinkSession();
	});

	test('a BEAT SYNC follower on the lane bar reads no bar offset; the MASTER reports its Link-bar offset', async () => {
		peer.peerDecks.answer = null;
		// Deck 2 plays one beat ahead too, exactly on the MASTER's bars.
		Object.assign(player.deckStates[2], {
			playing: true,
			is_master: false,
			anlz: { beatgrid: { beats, source: 'rekordbox' } },
			pitch: 1,
			beat_sync_enabled: true
		});
		await start({ 1: 0.5, 2: 0.5 });
		for (let i = 0; i < 3; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 5));
		}
		assert.equal(
			Math.abs(session.linkSession.barOffsetBeats),
			1,
			'LINK-103: the MASTER is a beat off the Link bar'
		);
		assert.equal(
			session.linkSession.followers[2]?.barOffsetBeats,
			0,
			JSON.stringify(session.linkSession.followers)
		);
		session.stopLinkSession();
	});

	test('control: a follower a beat off the MASTER bars reads that beat', async () => {
		peer.peerDecks.answer = null;
		Object.assign(player.deckStates[2], {
			playing: true,
			is_master: false,
			anlz: { beatgrid: { beats, source: 'rekordbox' } },
			pitch: 1,
			beat_sync_enabled: true
		});
		await start({ 1: 0.5, 2: 0 });
		for (let i = 0; i < 3; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 5));
		}
		assert.equal(
			Math.abs(session.linkSession.followers[2]?.barOffsetBeats),
			1,
			JSON.stringify(session.linkSession.followers)
		);
		assert.deepEqual(jumps, [], 'BEAT mode: reported, never jumped');
		session.stopLinkSession();
	});

	test('LINK-114: a BAR-mode follower a beat off the MASTER bars is jumped onto the lane bar', async () => {
		peer.peerDecks.answer = null;
		Object.assign(player.deckStates[2], {
			playing: true,
			is_master: false,
			anlz: { beatgrid: { beats, source: 'rekordbox' } },
			pitch: 1,
			beat_sync_enabled: true,
			sync_mode: 'bar'
		});
		await start({ 1: 0.5, 2: 0 });
		for (let i = 0; i < 4; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 5));
		}
		assert.equal(jumps.length, 1, JSON.stringify(jumps));
		assert.equal(jumps[0][0], 2);
		assert.equal(
			session.linkSession.followers[2]?.barOffsetBeats,
			0,
			'on the lane bar (the MASTER downbeat), not the Link bar'
		);
		assert.equal(
			Math.abs(session.linkSession.barOffsetBeats),
			1,
			'the BEAT-mode MASTER itself is left where it is'
		);
		session.stopLinkSession();
	});
});

// LINK-114 (the maintainer live on silver, Mon 12 Oct 2026 23:38: "2 and 3 ... their phase is syncing to the
// second beat/bar not the 1st"; mirror: bar_offset_beats -1, beat-locked). A BAR-mode deck joins
// the Link bar once per play; the snapshot reports bar phase at ONE instant; the re-anchor POST
// can never freeze the hold.
describe('BAR mode joins the Link bar (LINK-114)', () => {
	async function polls(n) {
		for (let i = 0; i < n; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 5));
		}
	}
	/** A 120 BPM grid whose first beat is beat `firstN` of its bar. */
	const gridFrom = (firstN) =>
		Array.from({ length: 2000 }, (_, i) => ({
			n: ((firstN - 1 + i) % 4) + 1,
			bpm: 120,
			t: i * 0.5
		}));

	test('a BAR-mode MASTER a beat ahead is placed once; a later DJ jump is kept; a new play places again', async () => {
		peer.peerDecks.answer = null;
		const eng = engine({ 1: 0.5 });
		session.installLinkSession(eng, async () => {});
		await session.startLinkSession();
		await polls(3);
		assert.deepEqual(jumps, [[1, -1]]);
		assert.equal(session.linkSession.barOffsetBeats, 0);
		// The DJ beat-jumps one beat on purpose: kept and reported, never undone in this play.
		await eng.beatJump(1, 1);
		jumps = [];
		await polls(3);
		assert.deepEqual(jumps, [], 'the DJ jump is kept');
		assert.equal(Math.abs(session.linkSession.barOffsetBeats), 1);
		// A pause and a new play is a new join: placed again.
		player.deckStates[1].playing = false;
		await polls(1);
		player.deckStates[1].playing = true;
		await polls(3);
		assert.equal(jumps.length, 1, JSON.stringify(jumps));
		assert.equal(session.linkSession.barOffsetBeats, 0);
		session.stopLinkSession();
	});

	test('control: a BEAT-mode MASTER a beat ahead stays and reports the offset', async () => {
		peer.peerDecks.answer = null;
		player.deckStates[1].sync_mode = 'beat';
		await start({ 1: 0.5 });
		await polls(3);
		assert.deepEqual(jumps, []);
		assert.equal(Math.abs(session.linkSession.barOffsetBeats), 1);
		session.stopLinkSession();
	});

	for (const firstN of [2, 3, 4]) {
		test(`a grid whose first beat is beat ${firstN} (first downbeat at index ${(5 - firstN) % 4}) is measured by its downbeat, not its index`, async () => {
			peer.peerDecks.answer = null;
			player.deckStates[1].sync_mode = 'beat';
			player.deckStates[1].anlz = { beatgrid: { beats: gridFrom(firstN) } };
			// Session beat at ctx t is 2t; deck index is 2(t + d). Its downbeats (index = 5 - firstN mod 4)
			// land on session bars when 2d = (5 - firstN) mod 4.
			const d = ((5 - firstN) % 4) / 2;
			await start({ 1: d });
			await polls(2);
			const snap = session.linkDeckBarPhases();
			assert.ok(snap !== null && snap.decks['1'] !== undefined, JSON.stringify(snap));
			assert.equal(snap.decks['1'].bar_offset_vs_link_beats, 0, JSON.stringify(snap));
			assert.equal(session.linkSession.barOffsetBeats, 0);
			// Control: the same timing on a grid that starts on beat 1 is NOT on the bar.
			session.stopLinkSession();
			player.deckStates[1].anlz = { beatgrid: { beats: gridFrom(1) } };
			await start({ 1: d });
			await polls(2);
			assert.notEqual(
				session.linkDeckBarPhases().decks['1'].bar_offset_vs_link_beats,
				0,
				'control'
			);
			session.stopLinkSession();
		});
	}

	test('the snapshot reads deck and Link at one instant: beat error near 0 and the offset whole', async () => {
		peer.peerDecks.answer = null;
		player.deckStates[1].sync_mode = 'beat';
		await start({ 1: 0.5 });
		await polls(2);
		const snap = session.linkDeckBarPhases();
		const one = snap.decks['1'];
		assert.ok(Math.abs(one.beat_error_beats) < 0.01, JSON.stringify(snap));
		assert.equal(Math.abs(one.bar_offset_vs_link_beats), 1);
		assert.equal(one.bar_offset_vs_lane_beats, 0, 'the lane follows this MASTER');
		assert.equal(one.is_master, true);
		assert.equal(one.sync_mode, 'beat');
		assert.ok(
			Math.abs(
				((((one.deck_beat_in_bar - snap.link_beat_in_bar - one.bar_offset_vs_link_beats) % 4) +
					4 +
					0.5) %
					4) -
					0.5
			) < 0.01,
			'deck - link = offset, at one instant'
		);
		session.stopLinkSession();
		assert.equal(session.linkDeckBarPhases(), null, 'no session, no snapshot');
	});

	test('a re-anchor POST that never answers cannot freeze the hold (locked_deck follows MASTER)', async () => {
		peer.peerDecks.answer = null;
		player.deckStates[1].sync_mode = 'beat';
		Object.assign(player.deckStates[2], {
			playing: true,
			is_master: false,
			anlz: { beatgrid: { beats } },
			pitch: 1,
			beat_sync_enabled: false,
			sync_mode: 'beat'
		});
		await start({ 1: 0, 2: 0.5 });
		await session.setLinkRole('on_air');
		await polls(3);
		let release;
		world.beatGate = new Promise((r) => {
			release = r;
		});
		for (const id of [1, 2, 3, 4]) player.deckStates[id].is_master = id === 2;
		player.deckStates[1].playing = false;
		await polls(4);
		assert.equal(
			session.linkSession.lockedDeck,
			2,
			'the lock follows the new MASTER while the POST hangs'
		);
		const diag = session.linkHoldTickHealth();
		assert.equal(diag.master_deck_now, 2);
		assert.ok(diag.hold_tick_age_ms !== null && diag.hold_tick_age_ms < 1000, JSON.stringify(diag));
		assert.ok(diag.reanchor_in_flight_ms !== null, 'the hung re-anchor is visible');
		release();
		await polls(2);
		assert.equal(session.linkHoldTickHealth().reanchor_in_flight_ms, null);
		world.beatGate = null;
		session.stopLinkSession();
	});
});

// BSYNC-01 (the maintainer on silver, Wed 14 Oct 2026: "RangeError: setTempoRatio: ratio 1.1788 outside the
// selected +-16% range on deck 4"): the Link hold wrote a tempo it knew the fader refuses.
describe("BSYNC-01: Link tempo out of a deck's range, and beat jumps under Link", () => {
	async function polls(n) {
		for (let i = 0; i < n; i += 1) {
			await session._pollLinkSessionForTests();
			await new Promise((r) => setTimeout(r, 5));
		}
	}

	test('FOLLOWING, 96 BPM session vs a 120 BPM deck at +-16% (0.8, 1.6 or 0.4): no tempo command, out_of_range with the reason', async () => {
		world.bpm = 96;
		await start(0);
		assert.deepEqual(dispatched, [], 'nothing the fader would refuse is sent');
		assert.equal(session.linkSession.lockState, 'out_of_range');
		assert.match(
			session.linkSession.rangeNote ?? '',
			/deck 1 .*120\.0 BPM.*96\.00 BPM.*\+-16%.*half or double/
		);
		assert.deepEqual(trims, [], 'no trim on a deck the session does not hold');
		session.stopLinkSession();
	});

	test('control: 110 BPM is inside +-16% (0.917): the tempo command is sent, no range note', async () => {
		world.bpm = 110;
		await start(0);
		assert.deepEqual(dispatched, [{ type: 'tempo', deck: 1, ratio: 110 / 120 }]);
		assert.equal(session.linkSession.rangeNote ?? null, null);
		session.stopLinkSession();
	});

	test('control: 240 BPM folds to double time (ratio 1), never out of range', async () => {
		world.bpm = 240;
		await start(0);
		assert.notEqual(session.linkSession.lockState, 'out_of_range');
		session.stopLinkSession();
	});

	test("ON AIR, a peer moves the session out of the deck's range: nothing dispatched, the notice says why", async () => {
		await start(0);
		await session.setLinkRole('on_air');
		await polls(2);
		dispatched = [];
		world.bpm = 96;
		await polls(2);
		assert.deepEqual(dispatched, [], 'no tempo the fader refuses');
		assert.match(session.linkSession.tempoNotice ?? '', /96\.00.*cannot reach.*\+-16%/);
		session.stopLinkSession();
	});

	for (const beatsJumped of [1, 4, 8]) {
		test(`default sync mode: a ${beatsJumped}-beat jump under Link is kept (no placement), bar offset ${beatsJumped % 4}`, async () => {
			peer.peerDecks.answer = null;
			player.deckStates[1].sync_mode = player._emptyDeckState(1).sync_mode; // the default a fresh deck gets
			const eng = engine(0);
			session.installLinkSession(eng, async () => {});
			await session.startLinkSession();
			await polls(2);
			await eng.beatJump(1, beatsJumped);
			jumps = [[1, beatsJumped]];
			await polls(3);
			assert.deepEqual(
				jumps,
				[[1, beatsJumped]],
				"only the DJ's own jump, never a placement jump after it"
			);
			assert.equal(session.linkSession.lockState, 'locked', 'still on the beat');
			assert.equal(Math.abs(session.linkSession.barOffsetBeats ?? 0) % 4, beatsJumped % 4);
			session.stopLinkSession();
		});
	}
});

// LINK-115 (Wed 14 Oct 2026, silver): an armed play refused in the background and nothing played.
describe('bounded quantized play (LINK-115)', () => {
	const fast = beats.map((b) => ({ ...b })); // the 120 BPM grid; the session runs at 240 (double time: ratio 1)
	let pauses;
	let gridRequests;
	let started;

	/** Deck 2's transport: play marks it playing and starts its playhead at `at` (never, when `stall`). */
	function armEngine({ stall = false } = {}) {
		const base = engine(0);
		started = {};
		return {
			...base,
			positionSec: (deck, t) => {
				const s = started[deck];
				if (deck === 1 || s === undefined)
					return deck === 1
						? base.positionSec(deck, t)
						: player.deckStates[deck].position_ms / 1000;
				if (stall || t < s.at) return s.cursor;
				return s.cursor + (t - s.at);
			},
			play: async (deck, at) => {
				plays.push([deck, at]);
				started[deck] = { at, cursor: player.deckStates[deck].position_ms / 1000 };
				player.deckStates[deck].playing = true;
			},
			pause: async (deck) => {
				pauses.push(deck);
				player.deckStates[deck].playing = false;
				delete started[deck];
			},
			requestBeatGrid: (deck) => gridRequests.push(deck)
		};
	}

	async function startArm(eng, tempoDispatch) {
		session.installLinkSession(
			eng,
			tempoDispatch ??
				(async (command) => {
					dispatched.push(command);
					player.deckStates[command.deck].pitch = command.ratio;
				})
		);
		await session.startLinkSession();
	}

	function cue2(anlz) {
		Object.assign(player.deckStates[1], { playing: false, is_master: false });
		Object.assign(player.deckStates[2], {
			playing: false,
			is_master: false,
			anlz,
			pitch: 1,
			position_ms: 10_000
		});
	}

	const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
	const errorToasts = () =>
		stores.toasts.filter((t) => t.kind === 'error' && /Link|played/.test(t.message));
	const nowSec = () => performance.now() / 1000;

	beforeEach(() => {
		world.bpm = 240; // a 1 s bar keeps the bound (2 bars + 1 s = 3 s) short
		pauses = [];
		gridRequests = [];
		stores.toasts.splice(0, stores.toasts.length);
		session.linkSession.lastArm = null; // each test reads its own outcome
		session._setArmClockStaleMsForTests?.(2000); // optional: the base run (TDD red) has no seam yet
	});

	// A failed assertion skips a test's own stop: stop here too, so its poll timers never outlive it.
	afterEach(() => {
		delete world.clockGate;
		session.stopLinkSession();
	});

	test('healthy control: starts on the bar, the outcome is on_bar, no toast (clock playing: null)', async () => {
		cue2({ beatgrid: { beats: fast } });
		await startArm(armEngine());
		assert.equal(clockBody().playing, null, 'start/stop sync is not in use, as on silver');
		session.armQuantizedPlay(2);
		await sleep(30);
		assert.equal(plays.length, 1, session.linkSession.lastArm?.reason ?? 'no play');
		const [, at] = plays[0];
		assert.ok(at > nowSec(), 'scheduled in the future');
		assert.ok(
			Math.abs((2 * 2 * at) / 4 - Math.round((2 * 2 * at) / 4)) < 1e-3,
			`on a 240 BPM bar, at ${at}`
		);
		assert.equal(session.linkSession.armed.stage, 'scheduled');
		await sleep((at - nowSec()) * 1000 + 600);
		assert.equal(
			session.linkSession.lastArm?.outcome,
			'on_bar',
			JSON.stringify(session.linkSession.lastArm)
		);
		assert.equal(session.linkSession.armed, null);
		assert.equal(plays.length, 1, 'no second play');
		assert.deepEqual(errorToasts(), []);
		session.stopLinkSession();
	});

	test('no grid: asks for it, and starts on the bar when it lands inside one bar', async () => {
		cue2(null);
		await startArm(armEngine());
		session.armQuantizedPlay(2);
		await sleep(30);
		assert.deepEqual(gridRequests, [2]);
		assert.equal(session.linkSession.armed.stage, 'waiting_grid');
		assert.equal(plays.length, 0, 'waits for the grid, does not play ungridded');
		player.deckStates[2].anlz = { beatgrid: { beats: fast } };
		await sleep(250);
		assert.equal(plays.length, 1);
		assert.ok(plays[0][1] > nowSec(), 'a bar start, in the future');
		assert.equal(session.linkSession.armed.stage, 'scheduled');
		session.stopLinkSession();
	});

	test('no grid within one bar: plays now unsynced, with the reason toasted and recorded', async () => {
		cue2(null);
		await startArm(armEngine());
		const pressed = performance.now();
		session.armQuantizedPlay(2);
		await sleep(1300); // one 240 BPM bar plus polling
		assert.equal(plays.length, 1, 'played');
		assert.ok(Math.abs(plays[0][1] - nowSec()) < 1.5, 'played now, not on a later bar');
		assert.ok(performance.now() - pressed < 3000, 'inside the bound');
		assert.equal(session.linkSession.lastArm.outcome, 'played_now');
		assert.match(session.linkSession.lastArm.reason, /no beat grid yet, played unsynced/);
		assert.equal(errorToasts().length, 1, 'one error toast (the client-error row rides it)');
		assert.equal(session.linkSession.armed, null);
		session.stopLinkSession();
	});

	test('scheduled but the deck never moves (stalled audio clock): plays now with the reason by the bound', async () => {
		cue2({ beatgrid: { beats: fast } });
		await startArm(armEngine({ stall: true }));
		const pressed = performance.now();
		session.armQuantizedPlay(2);
		await sleep(30);
		assert.equal(plays.length, 1);
		await sleep(3100 - (performance.now() - pressed));
		assert.equal(
			session.linkSession.lastArm?.outcome,
			'played_now',
			JSON.stringify(session.linkSession.lastArm)
		);
		assert.match(session.linkSession.lastArm.reason, /had not started by its Link bar/);
		assert.deepEqual(pauses, [2], 'the stuck schedule is stopped first');
		assert.equal(plays.length, 2, 'then played now');
		assert.equal(errorToasts().length, 1);
		session.stopLinkSession();
	});

	test('Link clock not answering (frozen beat): the arm plays now with the reason', async () => {
		cue2({ beatgrid: { beats: fast } });
		await startArm(armEngine());
		session._setArmClockStaleMsForTests(300);
		world.clockGate = new Promise(() => {}); // the next clock read never answers: the beat freezes
		await sleep(700);
		session.armQuantizedPlay(2);
		await sleep(30);
		assert.equal(session.linkSession.lastArm?.outcome, 'played_now');
		assert.match(session.linkSession.lastArm.reason, /Link clock not moving/);
		assert.equal(plays.length, 1);
		delete world.clockGate;
		session.stopLinkSession();
	});

	test('peers 0 -> 1 mid-session: the next arm starts on the bar', async () => {
		cue2({ beatgrid: { beats: fast } });
		world.peers = 0;
		await startArm(armEngine());
		assert.equal(session.linkQuantizedPlayDefault(), false, "alone: play is the engine's own");
		world.peers = 1;
		await session._pollLinkSessionForTests();
		assert.equal(session.linkQuantizedPlayDefault(), true);
		session.armQuantizedPlay(2);
		await sleep(30);
		assert.equal(plays.length, 1);
		assert.ok(plays[0][1] > nowSec());
		session.stopLinkSession();
	});

	test('Carabiner restart: an arm during the outage plays now with the reason; after it, on the bar', async () => {
		cue2({ beatgrid: { beats: fast } });
		await startArm(armEngine());
		world.clockDown = true;
		await session._pollLinkSessionForTests();
		session.armQuantizedPlay(2);
		await sleep(30);
		assert.equal(session.linkSession.lastArm?.outcome, 'played_now');
		assert.match(session.linkSession.lastArm.reason, /not live/);
		player.deckStates[2].playing = false;
		world.clockDown = false;
		await session._pollLinkSessionForTests();
		plays = [];
		session.armQuantizedPlay(2);
		await sleep(30);
		assert.equal(plays.length, 1);
		assert.ok(plays[0][1] > nowSec(), 'on a bar after the restart');
		session.stopLinkSession();
	});

	test('timeline jumps backwards right after arming: the deck still starts within the bound', async () => {
		cue2({ beatgrid: { beats: fast } });
		await startArm(armEngine());
		const pressed = performance.now();
		session.armQuantizedPlay(2);
		await sleep(30);
		world.startUs += (2 * 60e6) / world.bpm; // the session beat steps back two beats
		await session._pollLinkSessionForTests();
		await sleep(2500);
		assert.equal(
			session.linkSession.lastArm?.outcome,
			'on_bar',
			JSON.stringify(session.linkSession.lastArm)
		);
		assert.ok(performance.now() - pressed < 3100);
		session.stopLinkSession();
	});

	test('Shift+click on an armed deck plays now, no toast', async () => {
		cue2({ beatgrid: { beats: fast } });
		await startArm(armEngine());
		session.armQuantizedPlay(2);
		await sleep(30);
		session.playArmedNow(2);
		await sleep(30);
		assert.equal(session.linkSession.lastArm.outcome, 'played_now');
		assert.match(session.linkSession.lastArm.reason, /Shift\+click/);
		assert.deepEqual(pauses, [2]);
		assert.equal(plays.length, 2);
		assert.deepEqual(errorToasts(), []);
		session.stopLinkSession();
	});

	test('cancelled while its tempo is being set: never started', async () => {
		cue2({ beatgrid: { beats: fast } });
		let release;
		const gate = new Promise((r) => (release = r));
		await startArm(armEngine(), async (command) => {
			dispatched.push(command);
			await gate;
		});
		world.bpm = 250; // a tempo the deck does not have: the start sets tempo first
		await session._pollLinkSessionForTests();
		session.armQuantizedPlay(2);
		await sleep(30);
		assert.equal(session.linkSession.armed.stage, 'scheduling');
		session.cancelQuantizedPlay(2);
		release();
		await sleep(50);
		assert.equal(plays.length, 0, 'a cancelled press never starts the deck');
		assert.equal(session.linkSession.lastArm.outcome, 'cancelled');
		session.stopLinkSession();
	});

	test('control for the hang: a slow tempo set (300 ms) inside the bound still starts on the bar', async () => {
		cue2({ beatgrid: { beats: fast } });
		await startArm(armEngine(), async (command) => {
			dispatched.push(command);
			await sleep(300);
			player.deckStates[command.deck].pitch = command.ratio;
		});
		session.armQuantizedPlay(2);
		await sleep(400);
		assert.equal(plays.length, 1, JSON.stringify(session.linkSession.lastArm));
		assert.ok(plays[0][1] > nowSec(), 'a bar start in the future, not played now');
		assert.equal(session.linkSession.armed?.stage, 'scheduled');
		assert.equal(session.linkSession.lastArm, null);
	});

	test('placing the start hangs: plays now by the bound', async () => {
		cue2({ beatgrid: { beats: fast } });
		await startArm(armEngine(), async (command) => {
			dispatched.push(command);
			await new Promise(() => {});
		});
		world.bpm = 250;
		await session._pollLinkSessionForTests();
		const pressed = performance.now();
		session.armQuantizedPlay(2);
		await sleep(3400 - (performance.now() - pressed));
		assert.equal(
			session.linkSession.lastArm?.outcome,
			'played_now',
			JSON.stringify(session.linkSession.lastArm)
		);
		assert.match(session.linkSession.lastArm.reason, /did not finish in time/);
		assert.equal(plays.length, 1);
		session.stopLinkSession();
	});

	test('class: a Link trim release that fails in the background is an error toast', async () => {
		await startArm({
			...armEngine(),
			releaseTrim: async () => {
				throw new Error('engine said no');
			}
		});
		await session._pollLinkSessionForTests();
		session.stopLinkSession(); // retires deck 1's hold: releaseTrim rejects
		await sleep(20);
		assert.ok(
			stores.toasts.some(
				(t) => t.kind === 'error' && /dropping the Link trim failed/.test(t.message)
			),
			JSON.stringify(stores.toasts.map((t) => t.message))
		);
	});
});

// requirement: LINKCTX-01
// [if] Link is joined before the page has an audio graph (audio starts lazily, AUTOSTART) [then] the view renders the
//      Link state, leaves the audio-clock fields null and says why, and the poll records no error [else the
//      mirror never publishes and the page stops claiming agent orders]
// [if] the graph then exists [then] the audio-clock fields come back (control)
describe('LINKCTX-01: Link joined before the page has an audio graph', () => {
	const noGraph = () => ({ ...engine(0), contextNow: () => null, outputTimestamp: () => null });

	test('join, poll and view with no graph: Link state renders, audio fields null with the reason; control: with a graph they return', async () => {
		session.installLinkSession(noGraph(), async () => {});
		await session.startLinkSession();
		try {
			const view = ui.linkSessionView();
			assert.match(String(view.audio_clock), /no audio graph/, 'it says why');
			assert.equal(view.deck_bar_phase, null);
			assert.deepEqual(
				view.lane_grid,
				{ anchor_beat: 0, source: 'link', from: 'self' },
				'the Link count, no MASTER grid without a clock'
			);
			assert.equal(view.take_over.role, 'following', 'the Link state itself still renders');
			assert.equal(session.linkSession.lastError, null, 'the poll and hold tick recorded no error');
		} finally {
			session.stopLinkSession(); // a failed assert must not leave the poll holding the process open
		}
		await start(0);
		try {
			const live = ui.linkSessionView();
			assert.equal(live.audio_clock, null, 'control: with a graph there is nothing to explain');
			assert.notEqual(live.deck_bar_phase, null, 'control: the audio-clock fields return');
		} finally {
			session.stopLinkSession();
		}
	});

	test('the graph goes away mid-session (a clock rebuild) with the offset still measured: the view holds', async () => {
		const e = engine(0);
		session.installLinkSession(e, async () => {});
		await session.startLinkSession();
		assert.notEqual(
			ui.linkSessionView().deck_bar_phase,
			null,
			'precondition: measured with a graph'
		);
		const realPosition = e.positionSec;
		e.contextNow = () => null;
		// Strict, as the real engine: a position needs a real context time.
		e.positionSec = (deck, t) => {
			if (typeof t !== 'number') throw new TypeError('positionSec: contextTime must be a number');
			return realPosition(deck, t);
		};
		try {
			const view = ui.linkSessionView();
			assert.equal(view.deck_bar_phase, null);
			assert.equal(view.lane_grid.source, 'link', 'no MASTER grid without a clock');
			assert.match(String(view.audio_clock), /no audio graph/);
		} finally {
			session.stopLinkSession(); // a failed assert must not leave the poll holding the process open
		}
	});
});

describe('LINK-100 route teardown (#16199)', () => {
	const wiring = () => ({
		dispatch: async () => {},
		registerController: () => () => {},
		linkEngine: engine(0)
	});

	test('the route cleanup stops the live session, and a remount resumes it', async () => {
		const cleanup = features.installLinkFeatures(wiring());
		await lazy.startLinkSession();
		assert.equal(session.linkSessionOwnsTempo(), true, 'the session poll runs');
		cleanup();
		assert.equal(
			session.linkSessionOwnsTempo(),
			false,
			'the cleanup stopped the session timer, not only the engine reference'
		);
		const cleanupAgain = features.installLinkFeatures(wiring());
		try {
			assert.equal(await lazy.resumeLinkSession(), true, 'the remount re-attaches');
			assert.equal(session.linkSessionOwnsTempo(), true);
		} finally {
			cleanupAgain();
		}
	});
});
