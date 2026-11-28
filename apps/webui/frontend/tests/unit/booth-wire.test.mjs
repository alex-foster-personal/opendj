// requirement: B2BBOOTH-35
// requirement: B2BBOOTH-37
// requirement: B2BBOOTH-38
// requirement: B2BBOOTH-103
// requirement: B2BBOOTH-113
// [if] a committed load is receiving [then] resolve waits; ready/owned/local returns the engine's stable_id; failed or timeout rejects with the reason
// [if] the engine pushes an op, a partner control, a position, an epoch or a refusal [then] the feed hands the mirror exactly that, routed to the matching listener
// [if] the engine has not named side or role [then] the feed snapshot says null, never a default side
// [if] the audio laptop's mirror sends a sample [then] the store's sendPosition gets deck, frames, rate and the sample's own Link time
// [if] the engine's booth goes live [then] the wire loads and installs the mirror once; off uninstalls; live again reinstalls
// [if] the wire stops while the mirror loads [then] nothing is installed
// [if] the mirror fails to install [then] the failure is logged and not retried until the booth leaves live
// [if] the engine's decks push carries the committed track's resolution [then] resolve follows the push and asks GET /transfer never while the push answers
// [if] the push has nothing for the track [then] a slow safety poll (2 s, not 250 ms) asks GET /transfer and still resolves
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadRuneModule } from './load-rune-module.mjs';

let F;
let W;
before(async () => {
	F = await loadRuneModule("export { boothMirrorFeed } from '$lib/rb/link/booth/booth-feed';");
	W = await loadRuneModule(
		"export { startBoothWire, boothTransferDeps, boothDecksSource, BOOTH_RESOLVE_TIMEOUT_MS, BOOTH_RESOLVE_SAFETY_POLL_MS } from '$lib/rb/link/booth/booth-wire.svelte';"
	);
});

function fakeStore(view = {}) {
	const listeners = new Set();
	const store = {
		view: {
			state: 'off',
			side: null,
			role: null,
			settings: null,
			units: {
				'strip:1': {
					holder: 'joiner',
					pending: null,
					locked: true,
					locked_by: 'joiner',
					lease_until_us: null
				}
			},
			...view
		},
		watched: 0,
		unwatched: 0,
		sent: { controls: [], positions: [], proposals: [] },
		subscribe(listener) {
			listeners.add(listener);
			return () => listeners.delete(listener);
		},
		watch() {
			store.watched += 1;
			return () => (store.unwatched += 1);
		},
		propose: async (op) => {
			store.sent.proposals.push(op);
			return { refused: 'not_holder', seq: null, pid: 3 };
		},
		sendControl: (c) => store.sent.controls.push(c),
		sendPosition: (...args) => store.sent.positions.push(args),
		push(event) {
			for (const listener of listeners) listener(event, 1);
		},
		listeners: () => listeners.size
	};
	return store;
}

describe('B2BBOOTH-102 the feed gives a late consumer the catch-up', () => {
	test('catchUp is the store catch-up (ops as seq + by + op, both sides controls, positions) plus this side', () => {
		const store = fakeStore({ state: 'live', side: 'joiner' });
		const control = {
			side: 'joiner',
			unit: 'strip:2',
			ctl: 'fader',
			value: 0.3,
			cseq: 4,
			at_link_us: 1
		};
		const position = { deck: 1, pos_frames: 480, at_link_us: 7, rate: 1 };
		store.catchUp = () => ({
			seq: 2,
			ops: [
				{ seq: 1, by: 'inviter', op: { op: 'onair', side: 'inviter' }, pid: null },
				{ seq: 2, by: 'joiner', op: { op: 'loop_off', deck: 3 }, pid: 1 }
			],
			controls: [control],
			positions: [position]
		});
		const { feed } = F.boothMirrorFeed(store);
		assert.deepEqual(feed.catchUp(), {
			seq: 2,
			ops: [
				{ seq: 1, by: 'inviter', op: { op: 'onair', side: 'inviter' } },
				{ seq: 2, by: 'joiner', op: { op: 'loop_off', deck: 3 } }
			],
			controls: [control],
			positions: [position],
			side: 'joiner'
		});
	});
});

describe('B2BBOOTH-35 the feed routes the engine stream to the mirror', () => {
	test('each event reaches its listener, unchanged', () => {
		const store = fakeStore();
		const { feed, close } = F.boothMirrorFeed(store);
		const got = [];
		feed.onCommitted((op, seq) => got.push(['op', op, seq]));
		feed.onControl((c, trace) => got.push(['control', c, trace]));
		feed.onPosition((p) => got.push(['position', p]));
		feed.onEpoch(() => got.push(['epoch']));
		feed.onRefusal((reason, pid) => got.push(['refusal', reason, pid]));
		feed.onStateChange(() => got.push(['state']));
		const control = {
			side: 'inviter',
			unit: 'strip:1',
			ctl: 'trim',
			value: 0.4,
			cseq: 2,
			at_link_us: 9
		};
		const position = { deck: 2, pos_frames: 10, at_link_us: 11, rate: 1, clock: 'unknown' };
		store.push({
			type: 'op',
			committed: { seq: 1, by: 'inviter', op: { op: 'loop_off', deck: 1 }, pid: null }
		});
		store.push({ type: 'control', control, trace: { page_us: 1, engine_us: 2, peer_us: 3 } });
		store.push({ type: 'position', position });
		store.push({ type: 'epoch', epoch: 'e2' });
		store.push({ type: 'refusal', reason: 'clock_unknown', pid: 4 });
		store.push({ type: 'refusal', reason: 'not_holder', op: 'control' });
		store.push({ type: 'units', units: {} });
		store.push({ type: 'decks', decks: [] });
		assert.deepEqual(got, [
			['op', { op: 'loop_off', deck: 1 }, 1],
			['control', control, { page_us: 1, engine_us: 2, peer_us: 3 }],
			['position', position],
			['epoch'],
			['state'],
			['refusal', 'clock_unknown', 4],
			['refusal', 'not_holder', null],
			['state'],
			['state']
		]);
		close();
		assert.equal(store.listeners(), 0, 'close stops routing');
	});

	test('snapshot: null side and role stay null; settings name two outputs', () => {
		const store = fakeStore({ state: 'live' });
		const { feed } = F.boothMirrorFeed(store);
		assert.deepEqual(feed.snapshot(), {
			state: 'live',
			side: null,
			role: null,
			two_outputs: false
		});
		store.view.side = 'joiner';
		store.view.role = 'control';
		store.view.settings = {
			audio_laptop: 'inviter',
			two_outputs: true,
			lock_half_on_turn: { inviter: false, joiner: false }
		};
		assert.deepEqual(feed.snapshot(), {
			state: 'live',
			side: 'joiner',
			role: 'control',
			two_outputs: true
		});
		assert.deepEqual(feed.unit('strip:1'), { holder: 'joiner', locked: true });
	});

	test('propose and sendControl pass through; the engine answer comes back', async () => {
		const store = fakeStore();
		const { feed } = F.boothMirrorFeed(store);
		assert.deepEqual(await feed.propose({ op: 'cue', deck: 1, at_link_us: 1, pos_frames: 0 }), {
			refused: 'not_holder',
			pid: 3
		});
		feed.sendControl({ unit: 'strip:1', ctl: 'trim', value: 0.5 });
		assert.deepEqual(store.sent.controls, [{ unit: 'strip:1', ctl: 'trim', value: 0.5 }]);
	});
});

describe('B2BBOOTH-37 the audio laptop posts samples to its engine', () => {
	test('sendPosition carries deck, frames, rate and the sample time', () => {
		const store = fakeStore();
		const { feed } = F.boothMirrorFeed(store);
		feed.sendPosition({ deck: 3, pos_frames: 96_000, at_link_us: 5_000_123, rate: 1.02 });
		assert.deepEqual(store.sent.positions, [[3, 96_000, 1.02, 5_000_123]]);
	});
});

function fakeMirror({ fail = false } = {}) {
	const m = { installs: 0, uninstalls: 0, loads: 0, release: null };
	m.load = () => {
		m.loads += 1;
		return new Promise((resolve) => {
			m.release = () =>
				resolve({
					install: () => {
						if (fail) throw new Error('install exploded');
						m.installs += 1;
						return { uninstall: () => (m.uninstalls += 1) };
					}
				});
		});
	};
	return m;
}

describe('B2BBOOTH-38 the mirror installs while the engine booth is live, only then', () => {
	test('off: watched, nothing loaded; live: loaded and installed once; off: uninstalled; live again: reinstalled', async () => {
		const store = fakeStore();
		const mirror = fakeMirror();
		const wire = W.startBoothWire({ linkNowUs: () => 1, store, loadMirror: mirror.load });
		assert.equal(store.watched, 1);
		assert.equal(mirror.loads, 0, 'booth off: the mirror is not downloaded');
		store.view.state = 'live';
		store.push({ type: 'state', state: 'live' });
		store.push({ type: 'state', state: 'live' });
		assert.equal(mirror.loads, 1, 'one load while it is in flight');
		mirror.release();
		await wire.settled();
		assert.equal(mirror.installs, 1);
		assert.equal(wire.installed(), true);
		store.view.state = 'degraded';
		store.push({ type: 'state', state: 'degraded' });
		assert.equal(mirror.uninstalls, 0, 'degraded is still live');
		store.view.state = 'off';
		store.push({ type: 'state', state: 'off' });
		assert.equal(mirror.uninstalls, 1);
		assert.equal(wire.installed(), false);
		store.view.state = 'live';
		store.push({ type: 'state', state: 'live' });
		mirror.release();
		await wire.settled();
		assert.equal(mirror.installs, 2);
		wire.stop();
		assert.equal(mirror.uninstalls, 2);
		assert.equal(store.unwatched, 1);
	});

	test('stopped while loading: nothing installed', async () => {
		const store = fakeStore({ state: 'live' });
		const mirror = fakeMirror();
		const wire = W.startBoothWire({ linkNowUs: () => 1, store, loadMirror: mirror.load });
		assert.equal(mirror.loads, 1);
		wire.stop();
		mirror.release();
		await wire.settled();
		assert.equal(mirror.installs, 0);
		assert.equal(wire.installed(), false);
	});

	test('off before the load lands: nothing installed', async () => {
		const store = fakeStore({ state: 'live' });
		const mirror = fakeMirror();
		const wire = W.startBoothWire({ linkNowUs: () => 1, store, loadMirror: mirror.load });
		store.view.state = 'off';
		store.push({ type: 'state', state: 'off' });
		mirror.release();
		await wire.settled();
		assert.equal(mirror.installs, 0);
		wire.stop();
	});

	test('a failed install is logged and not retried until the booth leaves live', async () => {
		const store = fakeStore({ state: 'live' });
		const mirror = fakeMirror({ fail: true });
		const errors = [];
		const original = console.error;
		console.error = (...args) => errors.push(args.map(String).join(' '));
		try {
			const wire = W.startBoothWire({ linkNowUs: () => 1, store, loadMirror: mirror.load });
			mirror.release();
			await wire.settled();
			store.push({ type: 'state', state: 'live' });
			assert.equal(mirror.loads, 1, 'no retry loop');
			assert.equal(errors.length, 1);
			assert.match(errors[0], /install exploded/);
			store.view.state = 'off';
			store.push({ type: 'state', state: 'off' });
			store.view.state = 'live';
			store.push({ type: 'state', state: 'live' });
			assert.equal(mirror.loads, 2, 'control: leaving live re-arms the load');
			wire.stop();
		} finally {
			console.error = original;
		}
	});

	function fakeFetch(answers) {
		const calls = [];
		const send = async (url) => {
			calls.push(url);
			const next = answers.length > 1 ? answers.shift() : answers[0];
			return { ok: next.status === 200, status: next.status, json: async () => next.body };
		};
		return { calls, send };
	}
	const TRACK = {
		sha256: 'a'.repeat(64),
		bytes: 5,
		title: 'Pilot',
		artist: 'x',
		bpm: null,
		key: null,
		duration_s: 9,
		owner_track_id: 'o1'
	};
	const job = (state, extra = {}) => ({
		sha256: TRACK.sha256,
		owner_track_id: 'o1',
		state,
		stable_id: null,
		reason: null,
		error: null,
		percent: 0,
		...extra
	});
	const opts = (send, clock = { t: 0 }) => ({
		base: 'http://e',
		fetch: send,
		sleep: async (ms) => {
			clock.t += ms;
		},
		nowMs: () => clock.t
	});

	test('B2BBOOTH-103 describe asks this engine for its own track descriptor; an engine refusal rejects by name', async () => {
		const ok = fakeFetch([{ status: 200, body: TRACK }]);
		assert.deepEqual(await W.boothTransferDeps(opts(ok.send)).describeTrack('sid 1'), TRACK);
		assert.deepEqual(ok.calls, ['http://e/api/v1/b2b/booth/describe/sid%201']);
		const missing = fakeFetch([
			{ status: 404, body: { detail: { code: 'track_not_found', message: 'no track' } } }
		]);
		await assert.rejects(
			() => W.boothTransferDeps(opts(missing.send)).describeTrack('sid-2'),
			/404 track_not_found/
		);
	});

	test('B2BBOOTH-103 resolve waits through receiving and returns the engine stable_id for ready, owned or local', async () => {
		for (const state of ['ready', 'owned', 'local']) {
			const f = fakeFetch([
				{ status: 200, body: { tracks: [] } },
				{ status: 200, body: { tracks: [job('receiving', { percent: 40 })] } },
				{
					status: 200,
					body: {
						tracks: [
							job('queued', { sha256: 'b'.repeat(64) }),
							job(state, { stable_id: `sid-${state}` })
						]
					}
				}
			]);
			assert.equal(
				await W.boothTransferDeps(opts(f.send)).resolveLoad(TRACK),
				`sid-${state}`,
				state
			);
			assert.equal(f.calls.length, 3, 'polled until it resolved, not once more');
		}
	});

	test('B2BBOOTH-103 a failed transfer or a timeout rejects with the reason, never another track', async () => {
		const failed = fakeFetch([
			{
				status: 200,
				body: { tracks: [job('failed', { reason: 'not found', error: 'sha mismatch' })] }
			}
		]);
		await assert.rejects(
			() => W.boothTransferDeps(opts(failed.send)).resolveLoad(TRACK),
			/not found sha mismatch/
		);
		const other = fakeFetch([
			{
				status: 200,
				body: { tracks: [job('ready', { owner_track_id: 'someone-else', stable_id: 'wrong' })] }
			}
		]);
		const clock = { t: 0 };
		await assert.rejects(
			() => W.boothTransferDeps(opts(other.send, clock)).resolveLoad(TRACK),
			/not found after 180 s \(last: not seen/
		);
		assert.ok(clock.t >= W.BOOTH_RESOLVE_TIMEOUT_MS, 'it waited the whole timeout');
		const forbidden = fakeFetch([
			{ status: 403, body: { detail: { code: 'shared_booth_off', message: 'off' } } }
		]);
		await assert.rejects(
			() => W.boothTransferDeps(opts(forbidden.send)).resolveLoad(TRACK),
			/403 shared_booth_off/
		);
	});

	// ---------------------------------------------------------------- B2BBOOTH-113: the decks push

	/** A decks source the test drives: `push(decks)` is the engine's `decks` event. */
	function fakeDecks(initial = []) {
		const listeners = new Set();
		const src = {
			view: initial,
			decks: () => src.view,
			onDecks(cb) {
				listeners.add(cb);
				return () => listeners.delete(cb);
			},
			push(decks) {
				src.view = decks;
				for (const cb of [...listeners]) cb();
			},
			listeners: () => listeners.size
		};
		return src;
	}
	const deckView = (resolution, track = TRACK, deck = 3) => ({
		deck,
		track,
		playing: false,
		pos_frames: 0,
		at_link_us: 0,
		loop: null,
		resolution
	});
	/** A sleep the test releases by hand, recording each wait it was asked for. */
	function heldSleep() {
		const held = { waits: [], release: null };
		held.sleep = (ms) => {
			held.waits.push(ms);
			return new Promise((resolve) => (held.release = resolve));
		};
		return held;
	}
	const flush = async () => {
		for (let i = 0; i < 10; i += 1) await new Promise((resolve) => setImmediate(resolve));
	};

	test(
		'B2BBOOTH-113 resolve follows the decks push and never polls while the push answers',
		{ timeout: 5000 },
		async () => {
			const f = fakeFetch([{ status: 200, body: { tracks: [] } }]);
			const decks = fakeDecks([
				deckView({ state: 'receiving', stable_id: null, reason: 'receiving 40%', percent: 40 })
			]);
			const held = heldSleep();
			const pending = W.boothTransferDeps({
				base: 'http://e',
				fetch: f.send,
				sleep: held.sleep,
				nowMs: () => 0,
				decks
			}).resolveLoad(TRACK);
			await flush();
			assert.equal(f.calls.length, 0, 'the push already named the track: no GET /transfer');
			decks.push([
				deckView(null, null, 1),
				deckView({ state: 'ready', stable_id: 'usb-peer-ab-o1', reason: null })
			]);
			assert.equal(await pending, 'usb-peer-ab-o1');
			assert.equal(f.calls.length, 0, 'resolved from the push alone');
			assert.equal(decks.listeners(), 0, 'it stops listening once settled');
		}
	);

	test(
		'B2BBOOTH-113 a failed resolution in the push rejects with its reason',
		{ timeout: 5000 },
		async () => {
			const f = fakeFetch([{ status: 200, body: { tracks: [] } }]);
			const decks = fakeDecks([
				deckView({ state: 'failed', stable_id: null, reason: 'failed: needs_lan_path' })
			]);
			await assert.rejects(
				() =>
					W.boothTransferDeps({
						base: 'http://e',
						fetch: f.send,
						sleep: heldSleep().sleep,
						nowMs: () => 0,
						decks
					}).resolveLoad(TRACK),
				/failed: needs_lan_path/
			);
			assert.equal(f.calls.length, 0);
		}
	);

	test(
		'B2BBOOTH-113 with nothing in the push the slow safety poll asks the engine and resolves',
		{ timeout: 5000 },
		async () => {
			assert.equal(
				W.BOOTH_RESOLVE_SAFETY_POLL_MS,
				2000,
				'the safety poll is slow; the push carries the fast path'
			);
			const f = fakeFetch([
				{ status: 200, body: { tracks: [] } },
				{ status: 200, body: { tracks: [job('owned', { stable_id: 'sid-own' })] } }
			]);
			const decks = fakeDecks([
				deckView(
					{ state: 'ready', stable_id: 'wrong', reason: null },
					{ ...TRACK, owner_track_id: 'someone-else' }
				)
			]);
			const held = heldSleep();
			const pending = W.boothTransferDeps({
				base: 'http://e',
				fetch: f.send,
				sleep: held.sleep,
				nowMs: () => 0,
				decks
			}).resolveLoad(TRACK);
			await flush();
			assert.equal(
				f.calls.length,
				1,
				'no resolution for this track in the push: one GET at the start'
			);
			assert.deepEqual(held.waits, [2000]);
			held.release();
			assert.equal(
				await pending,
				'sid-own',
				'the safety poll found it; another track in the push is never taken'
			);
			assert.equal(f.calls.length, 2);
		}
	);

	test('B2BBOOTH-113 the store adapter reports decks events and the current decks', () => {
		const store = fakeStore({ decks: [deckView(null)] });
		const source = W.boothDecksSource(store);
		let fired = 0;
		const off = source.onDecks(() => (fired += 1));
		store.push({ type: 'units', units: {} });
		store.push({ type: 'decks', decks: [] });
		assert.equal(fired, 1, 'only a decks event wakes the resolver');
		assert.deepEqual(source.decks(), [deckView(null)]);
		off();
		assert.equal(store.listeners(), 0);
	});
});

// requirement: B2BBOOTH-122
describe('B2BBOOTH-122 going live shows the four-deck view', () => {
	test('the mirror installs: showFourDecks runs once; staying live does not run it again', async () => {
		const store = fakeStore();
		const mirror = fakeMirror();
		let shown = 0;
		const wire = W.startBoothWire({
			linkNowUs: () => 1,
			store,
			loadMirror: mirror.load,
			showFourDecks: async () => void (shown += 1)
		});
		assert.equal(shown, 0, 'booth off: the layout is left alone');
		store.view.state = 'live';
		store.push({ type: 'state', state: 'live' });
		mirror.release();
		await wire.settled();
		assert.equal(shown, 1);
		store.view.state = 'degraded';
		store.push({ type: 'state', state: 'degraded' });
		store.push({ type: 'units', units: {} });
		assert.equal(shown, 1, 'if every live event re-expands the decks then broken');
		wire.stop();
	});
	test('a failed install does not touch the layout', async () => {
		const store = fakeStore({ state: 'live' });
		const mirror = fakeMirror({ fail: true });
		let shown = 0;
		const wire = W.startBoothWire({
			linkNowUs: () => 1,
			store,
			loadMirror: mirror.load,
			showFourDecks: async () => void (shown += 1)
		});
		mirror.release();
		await wire.settled();
		assert.equal(shown, 0);
		wire.stop();
	});
});
