// requirement: B2BBOOTH-16
// requirement: B2BBOOTH-94
// requirement: B2BBOOTH-96
// requirement: B2BBOOTH-36
// [if] a subscriber does not receive every committed op once, in seq order, from the engine stream [then] the mirror applies a different booth
// [if] a stream that reconnects on the same epoch re-delivers ops it already delivered [then] fail
// [if] a new epoch does not reset the store and announce itself [then] fail
// [if] a late subscriber with replay does not start from the same epoch, ops, settings and units [then] fail
// [if] more than one control per (unit, ctl) is in flight to the engine, or an older value is sent after a newer one [then] fail
// [if] the engine's refusal reason does not reach the page [then] fail
// The store decides nothing: every fact here comes from the engine's pushes or its answers.
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadRuneModule } from './load-rune-module.mjs';

let S;
const E1 = '0123456789abcdef';
const E2 = 'fedcba9876543210';

before(async () => {
	S = await loadRuneModule("export { BoothStore } from '$lib/rb/link/booth/booth.svelte';");
});

function units(holder = 'inviter') {
	const out = {};
	for (const u of [
		'deck:1',
		'deck:2',
		'deck:3',
		'deck:4',
		'strip:1',
		'strip:2',
		'strip:3',
		'strip:4',
		'xfader',
		'master'
	]) {
		out[u] = {
			holder: u.endsWith('3') || u.endsWith('4') ? 'joiner' : holder,
			pending: null,
			locked: false,
			locked_by: null,
			lease_until_us: null
		};
	}
	return out;
}

const SETTINGS = {
	audio_laptop: 'inviter',
	two_outputs: false,
	lock_half_on_turn: { inviter: false, joiner: false }
};

function snapshot(epoch, ops, extra = {}) {
	return {
		type: 'snapshot',
		state: 'live',
		epoch,
		side: 'joiner',
		seq: ops.length,
		ops,
		controls: [],
		positions: [],
		settings: SETTINGS,
		role: 'control',
		units: units(),
		onair: 'inviter',
		...extra
	};
}

function play(seq, deck = 1) {
	return {
		seq,
		by: deck <= 2 ? 'inviter' : 'joiner',
		pid: null,
		op: { op: 'play', deck, at_link_us: 1000 + seq, pos_frames: seq }
	};
}

/** A fake socket the test opens and feeds; a fake fetch that records and answers on demand. */
function harness() {
	const sockets = [];
	const posts = [];
	const store = new S.BoothStore({
		clock: () => 5_000_000,
		base: 'http://engine.test',
		socket: (url) => {
			const s = {
				url,
				sent: [],
				onopen: null,
				onmessage: null,
				onclose: null,
				onerror: null,
				closed: false,
				send(d) {
					this.sent.push(JSON.parse(d));
				},
				close() {
					this.closed = true;
				}
			};
			sockets.push(s);
			return s;
		},
		fetch: (url, init) =>
			new Promise((resolve) => posts.push({ url, body: JSON.parse(init.body), resolve }))
	});
	const push = (frame) => sockets.at(-1).onmessage({ data: JSON.stringify(frame) });
	const answer = (i, status, body) =>
		posts[i].resolve({ ok: status < 300, status, json: async () => body });
	return { store, sockets, posts, push, answer };
}

describe('booth store: a thin subscriber of the engine stream', () => {
	test('the stream url is the engine booth stream over ws', () => {
		const h = harness();
		h.store.watch();
		assert.equal(h.sockets[0].url, 'ws://engine.test/api/v1/b2b/booth/stream');
		h.store.unwatch();
	});

	test('every committed op reaches subscribers once, in seq order; a reconnect on the same epoch re-delivers none', () => {
		const h = harness();
		const seen = [];
		h.store.subscribe((e) => e.type === 'op' && seen.push(e.committed.seq));
		h.store.watch();
		h.push(snapshot(E1, [play(1), play(2)]));
		h.push({
			type: 'op',
			committed: play(3, 3),
			trace: { page_us: 1, engine_us: 2, inviter_us: 3, peer_us: 4 }
		});
		assert.deepEqual(seen, [1, 2, 3]);
		assert.equal(h.store.view.seq, 3);
		// The engine stream drops (a page reload looks the same to the engine): the new snapshot repeats 1..3, then 4.
		h.store.onPush(snapshot(E1, [play(1), play(2), play(3, 3), play(4)]));
		assert.deepEqual(seen, [1, 2, 3, 4], 'nothing delivered twice');
		assert.deepEqual(
			h.store.committed().map((c) => c.seq),
			[1, 2, 3, 4]
		);
		h.store.unwatch();
	});

	test('a new epoch resets the store and announces itself before its ops', () => {
		const h = harness();
		const events = [];
		h.store.subscribe((e) =>
			events.push(
				e.type === 'op' ? `op${e.committed.seq}` : e.type === 'epoch' ? `epoch:${e.epoch}` : e.type
			)
		);
		h.store.onPush(snapshot(E1, [play(1), play(2)]));
		h.store.onPush(snapshot(E2, [play(1)]));
		assert.deepEqual(
			events.filter((e) => e.startsWith('op') || e.startsWith('epoch')),
			[`epoch:${E1}`, 'op1', 'op2', `epoch:${E2}`, 'op1']
		);
		assert.equal(h.store.view.epoch, E2);
		assert.equal(h.store.view.seq, 1);
	});

	test('replay hands a late subscriber the same epoch, settings, units and ops', () => {
		const h = harness();
		h.store.onPush(snapshot(E1, [play(1)]));
		h.store.onPush({
			type: 'settings',
			settings: { ...SETTINGS, audio_laptop: 'joiner' },
			role: 'audio'
		});
		const events = [];
		h.store.subscribe((e) => events.push(e), { replay: true });
		assert.deepEqual(
			events.map((e) => e.type),
			['epoch', 'state', 'settings', 'units', 'op']
		);
		assert.equal(events[2].role, 'audio');
		assert.equal(h.store.role, 'audio');
		assert.equal(h.store.holds('deck:3'), true, 'holds() reads the engine units for this side');
		assert.equal(h.store.holds('deck:1'), false);
	});

	test('controls: one in flight per key, the newest replaces unsent values, other keys go at once', async () => {
		const h = harness();
		h.store.onPush(snapshot(E1, []));
		for (const value of [0.1, 0.2, 0.3, 0.4])
			h.store.sendControl({ unit: 'strip:3', ctl: 'fader', value });
		h.store.sendControl({ unit: 'strip:3', ctl: 'trim', value: 0.9 });
		assert.deepEqual(
			h.posts.map((p) => [p.body.ctl, p.body.value]),
			[
				['fader', 0.1],
				['trim', 0.9]
			]
		);
		assert.equal(h.posts[0].url, 'http://engine.test/api/v1/b2b/booth/intent');
		assert.equal(
			h.posts[0].body.t_page_us,
			5_000_000,
			'every intent carries the page time for the latency trace'
		);
		h.answer(0, 200, { accepted: true });
		await new Promise((r) => setTimeout(r, 0));
		assert.deepEqual(
			h.posts.map((p) => [p.body.ctl, p.body.value]),
			[
				['fader', 0.1],
				['trim', 0.9],
				['fader', 0.4]
			],
			'0.2 and 0.3 were never sent'
		);
	});

	test("the engine's refusal reason reaches the page as an event and on the view", async () => {
		const h = harness();
		h.store.onPush(snapshot(E1, []));
		const refusals = [];
		h.store.subscribe((e) => e.type === 'refusal' && refusals.push(e.reason));
		const pending = h.store.propose({ op: 'play', deck: 1, at_link_us: 1, pos_frames: 0 });
		h.answer(0, 409, { detail: { code: 'not_holder', message: 'grab it first' } });
		assert.deepEqual(await pending, { refused: 'not_holder', seq: null, pid: null });
		h.store.onPush({ type: 'refusal', pid: 4, reason: 'not_your_setting' });
		assert.deepEqual(refusals, ['not_holder', 'not_your_setting']);
		assert.deepEqual(h.store.view.last_refusal, { op: 'proposal', reason: 'not_your_setting' });
		// B2BBOOTH-36: the pushed refusal names the proposal (pid) so the mirror shows it on its unit.
		const pids = [];
		h.store.subscribe((e) => e.type === 'refusal' && pids.push(e.pid ?? null));
		h.store.onPush({ type: 'refusal', pid: 9, reason: 'clock_unknown' });
		assert.deepEqual(pids, [9]);
	});

	test('position samples go to /position, newest wins per deck, never without a time', () => {
		const h = harness();
		h.store.sendPosition(1, 100, 1, 77);
		h.store.sendPosition(1, 200, 1, 78);
		h.store.sendPosition(2, 300, 0, 79);
		assert.deepEqual(
			h.posts.map((p) => [p.url.endsWith('/position'), p.body.deck, p.body.pos_frames]),
			[
				[true, 1, 100],
				[true, 2, 300]
			]
		);
	});

	test('while the socket is open, intents ride it as {id, intent} frames, answered after their events', async () => {
		const h = harness();
		h.store.watch();
		h.sockets[0].onopen();
		h.push(snapshot(E1, []));
		const pending = h.store.propose({ op: 'loop_off', deck: 3 });
		const frame = h.sockets[0].sent[0];
		assert.deepEqual(frame.intent, {
			kind: 'op',
			op: { op: 'loop_off', deck: 3 },
			t_page_us: 5_000_000
		});
		assert.equal(h.posts.length, 0, 'no HTTP request while the socket is open');
		h.push({ type: 'answer', id: frame.id, refused: null, seq: null, pid: 7 });
		assert.deepEqual(await pending, { refused: null, seq: null, pid: 7 });
		const refused = h.store.propose({ op: 'release', unit: 'deck:1' });
		h.push({
			type: 'answer',
			id: h.sockets[0].sent[1].id,
			refused: 'not_holder',
			status: 409,
			message: 'grab it first'
		});
		assert.equal((await refused).refused, 'not_holder');
		const broken = h.store.propose({ op: 'end' });
		h.push({
			type: 'answer',
			id: h.sockets[0].sent[2].id,
			refused: 'bad_field',
			status: 422,
			message: 'x'
		});
		await assert.rejects(
			broken,
			/422 bad_field/,
			'a shape error is a defect, never a quiet refusal'
		);
		h.store.sendControl({ unit: 'strip:3', ctl: 'trim', value: 0.5 });
		assert.equal(h.sockets[0].sent[3].intent.ctl, 'trim');
		const orphan = h.store.propose({ op: 'end' });
		h.sockets[0].onclose({ code: 1006 });
		assert.equal((await orphan).refused, 'stream_closed', 'a frame with no answer coming says so');
		h.store.unwatch();
	});

	test('the stream reconnects after it closes, and stops when unwatched', async () => {
		const h = harness();
		h.store.watch();
		h.sockets[0].onclose({ code: 1006 });
		assert.equal(h.store.view.stream, 'closed');
		await new Promise((r) => setTimeout(r, 300));
		assert.equal(h.sockets.length, 2, 'a new socket after the first backoff step');
		h.store.unwatch();
		assert.equal(h.sockets[1].closed, true);
	});
});

describe('B2BBOOTH-102 catchUp: a late consumer starts from everything this epoch', () => {
	// requirement: B2BBOOTH-102
	const own = {
		side: 'joiner',
		unit: 'strip:3',
		ctl: 'fader',
		value: 0.2,
		cseq: 5,
		at_link_us: 10
	};
	const partner = {
		side: 'inviter',
		unit: 'strip:1',
		ctl: 'eq.low',
		value: 0.9,
		cseq: 2,
		at_link_us: 11
	};
	const pos = (deck, frames) => ({ deck, pos_frames: frames, at_link_us: 20 + frames, rate: 1 });

	test('ops, BOTH sides controls (own ones are not re-emitted live) and the newest position per deck', () => {
		const h = harness();
		const live = [];
		h.store.subscribe((event) => live.push(event.type));
		h.store.onPush(
			snapshot(E1, [play(1), play(2)], { controls: [own, partner], positions: [pos(1, 100)] })
		);
		assert.equal(
			live.filter((t) => t === 'control').length,
			1,
			'only the partner control is emitted live; both are kept'
		);
		h.store.onPush({ type: 'op', committed: play(3) });
		h.store.onPush({ type: 'control', control: { ...partner, value: 0.1, cseq: 3 } });
		h.store.onPush({ type: 'position', position: pos(1, 200) });
		h.store.onPush({ type: 'position', position: pos(2, 50) });
		const caught = h.store.catchUp();
		assert.equal(caught.seq, 3);
		assert.deepEqual(
			caught.ops.map((c) => c.seq),
			[1, 2, 3]
		);
		assert.deepEqual(caught.controls, [own, { ...partner, value: 0.1, cseq: 3 }]);
		assert.deepEqual(caught.positions, [pos(1, 200), pos(2, 50)]);
	});

	test('a new epoch empties it; a reconnect on the same epoch keeps it', () => {
		const h = harness();
		h.store.onPush(snapshot(E1, [play(1)], { controls: [own], positions: [pos(1, 100)] }));
		h.store.onPush(snapshot(E1, [play(1)], { controls: [own], positions: [pos(1, 100)] }));
		assert.equal(h.store.catchUp().controls.length, 1);
		h.store.onPush(snapshot(E2, []));
		assert.deepEqual(h.store.catchUp(), { seq: 0, ops: [], controls: [], positions: [] });
	});
});

describe('B2BBOOTH-107 the engine decks view (S1c) reaches the page', () => {
	// requirement: B2BBOOTH-107
	const deck1 = {
		deck: 1,
		track: {
			sha256: 'a'.repeat(64),
			bytes: 10,
			title: 't',
			artist: 'a',
			bpm: 120,
			key: null,
			duration_s: 1
		},
		playing: true,
		pos_frames: 4800,
		at_link_us: 99,
		loop: null,
		resolution: { state: 'receiving', percent: 40 }
	};

	test('a decks push is kept in view.decks and emitted, never thrown on', () => {
		const h = harness();
		const got = [];
		h.store.subscribe((event) => got.push(event));
		h.store.onPush(snapshot(E1, []));
		assert.deepEqual(h.store.view.decks, [], 'a snapshot without decks reads as none, not stale');
		h.store.onPush({ type: 'decks', decks: [deck1] });
		assert.deepEqual(h.store.view.decks, [deck1]);
		assert.deepEqual(got.at(-1), { type: 'decks', decks: [deck1] });
	});

	test('the snapshot carries the decks too, and a later snapshot without them clears them', () => {
		const h = harness();
		const got = [];
		h.store.subscribe((event) => got.push(event.type));
		h.store.onPush(snapshot(E1, [], { decks: [deck1] }));
		assert.deepEqual(h.store.view.decks, [deck1]);
		assert.ok(got.includes('decks'));
		h.store.onPush(snapshot(E1, []));
		assert.deepEqual(h.store.view.decks, []);
	});
});

// requirement: B2BBOOTH-121
describe('B2BBOOTH-121 the front door calls this laptop engine and reports its refusal', () => {
	function doorHarness(status, body) {
		const calls = [];
		const store = new S.BoothStore({
			clock: () => 5_000_000,
			base: 'http://engine.test',
			socket: () => ({ send() {}, close() {} }),
			fetch: async (url, init) => {
				calls.push({
					url,
					method: init.method,
					body: init.body === undefined ? null : JSON.parse(init.body)
				});
				return { ok: status < 300, status, json: async () => body };
			}
		});
		return { store, calls };
	}
	test('start posts the room choice to /booth/start; leave deletes /booth', async () => {
		const h = doorHarness(200, { state: 'opening' });
		assert.deepEqual(await h.store.start('partner'), { refused: null, message: null });
		assert.deepEqual(await h.store.leave(), { refused: null, message: null });
		assert.deepEqual(h.calls, [
			{
				url: 'http://engine.test/api/v1/b2b/booth/start',
				method: 'POST',
				body: { audio_laptop: 'partner' }
			},
			{ url: 'http://engine.test/api/v1/b2b/booth', method: 'DELETE', body: null }
		]);
	});
	for (const status of [409, 502]) {
		test(`a ${status} is the engine's refusal with its code and message, not a throw`, async () => {
			const h = doorHarness(status, {
				detail: { code: 'peer_refused', message: 'the partner answered 404 booth_off' }
			});
			assert.deepEqual(await h.store.start('this'), {
				refused: 'peer_refused',
				message: 'the partner answered 404 booth_off'
			});
		});
	}
	test('any other failure throws with the status (fail fast, never a silent no-op)', async () => {
		const h = doorHarness(500, { detail: { code: 'boom', message: 'engine fell over' } });
		await assert.rejects(h.store.start('this'), /500 boom: engine fell over/);
	});
});
