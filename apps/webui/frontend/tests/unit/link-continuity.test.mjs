// requirement: B2BSLO-05
// [if] the bounded queue overflows [then] the OLDEST samples go, and the count is reported once in the next batch
// [if] a flush fails with a network error or 5xx [then] the same batch is sent again, nothing lost
// [if] a retried batch carries a new batch_id [then] the engine cannot recognize the replay, fail
// [if] the stop's last flush lands while a POST is in flight [then] it still runs after it, nothing stranded
// [if] the page is hidden for unload with samples queued [then] they leave as a keepalive POST, not lost
// [if] samples queued behind an in-flight batch are not sent on unload [then] fail
// [if] an unload backlog exceeds the keepalive budget [then] the excess is reported as dropped, never silent
// [if] a pagehide POST fails and the page lives on (bfcache) [then] its samples are reported as dropped
// [if] a near-budget pending batch leaves no room for the queue's batch [then] it yields, counted dropped
// [if] pagehide takes an in-flight batch and the page comes back [then] that flush settles cleanly
// [if] a flush is refused (4xx) [then] its samples are counted as dropped, never silently gone
// [if] a phase/tempo/drop sample has no Link time yet [then] it is not recorded; a gap still is
// [if] a perf row is a gap kind below error severity [then] it is not an audible gap (control)
// [if] the TS gap kinds drift from GAP_PERF_KINDS in apps/b2b_sync/link_continuity.py [then] fail
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, describe, test } from 'node:test';
import { fileURLToPath } from 'node:url';

import { loadTypeScriptModule } from './load-typescript.mjs';

const BASE = 'http://127.0.0.1:9';
let lc;
let live;

before(async () => {
	lc = await loadTypeScriptModule('src/lib/rb/link/link-continuity.ts');
	live = await loadTypeScriptModule('src/lib/rb/link/link-continuity.svelte.ts', {
		viteApiBase: BASE
	});
});

const stamp = (t) => ({ t_link_us: t, session_beat: t === null ? null : t / 500_000 });
const tempo = (t, bpm = 124) => lc.tempoSample(stamp(t), 'tempo_seen', bpm, null);

describe('continuity queue (B2BSLO-05)', () => {
	test('a full queue drops its oldest samples and reports the count once', () => {
		const queue = lc.createContinuityQueue(3);
		for (let t = 1; t <= 5; t += 1) lc.enqueueSample(queue, tempo(t));
		assert.deepEqual(
			queue.samples.map((s) => s.t_link_us),
			[3, 4, 5],
			'the newest are kept'
		);
		assert.equal(queue.dropped, 2);
		const batch = lc.takeBatch(queue, 'page-x');
		assert.equal(batch.dropped, 2);
		assert.deepEqual(
			batch.samples.map((s) => s.t_link_us),
			[3, 4, 5]
		);
		assert.equal(queue.dropped, 0, 'reported once: the next batch does not repeat it');
		lc.settleBatch(queue, 'accepted');
		assert.equal(lc.takeBatch(queue, 'page-x'), null, 'nothing left to say');
	});

	test('a failed flush keeps its batch: the same samples go again, new ones wait behind it', () => {
		const queue = lc.createContinuityQueue(100);
		lc.enqueueSample(queue, tempo(1));
		lc.enqueueSample(queue, tempo(2));
		const first = lc.takeBatch(queue, 'page-x');
		lc.settleBatch(queue, lc.outcomeForStatus(null));
		lc.enqueueSample(queue, tempo(3));
		const again = lc.takeBatch(queue, 'page-x');
		assert.deepEqual(
			again.samples.map((s) => s.t_link_us),
			[1, 2],
			'the retried batch is the failed one'
		);
		assert.equal(again, first);
		assert.equal(
			again.batch_id,
			first.batch_id,
			'a retry keeps its batch_id so the engine can drop a replay'
		);
		lc.settleBatch(queue, 'accepted');
		assert.deepEqual(
			lc.takeBatch(queue, 'page-x').samples.map((s) => s.t_link_us),
			[3]
		);
	});

	test('a refused batch is counted as dropped, with the drops it carried', () => {
		const queue = lc.createContinuityQueue(2);
		for (let t = 1; t <= 3; t += 1) lc.enqueueSample(queue, tempo(t));
		lc.takeBatch(queue, 'page-x');
		lc.settleBatch(queue, lc.outcomeForStatus(422));
		assert.equal(queue.dropped, 3, '2 refused samples + 1 drop the batch was carrying');
		assert.deepEqual(
			lc.takeBatch(queue, 'page-x', () => 'b-next'),
			{ page_id: 'page-x', batch_id: 'b-next', dropped: 3, samples: [] }
		);
	});

	test('every new batch gets a fresh batch_id (control for the retry keeping its own)', () => {
		const queue = lc.createContinuityQueue(10);
		lc.enqueueSample(queue, tempo(1));
		const first = lc.takeBatch(queue, 'p');
		lc.settleBatch(queue, 'accepted');
		lc.enqueueSample(queue, tempo(2));
		const second = lc.takeBatch(queue, 'p');
		assert.ok(first.batch_id && second.batch_id);
		assert.notEqual(first.batch_id, second.batch_id);
	});

	test('a batch is at most the wire max; the rest follows', () => {
		const queue = lc.createContinuityQueue(5000);
		for (let t = 1; t <= lc.CONTINUITY_BATCH_MAX + 7; t += 1) lc.enqueueSample(queue, tempo(t));
		assert.equal(lc.takeBatch(queue, 'p').samples.length, lc.CONTINUITY_BATCH_MAX);
		lc.settleBatch(queue, 'accepted');
		assert.equal(lc.takeBatch(queue, 'p').samples.length, 7);
	});

	test('retry vs refused by status', () => {
		for (const status of [null, 500, 503, 408, 429])
			assert.equal(lc.outcomeForStatus(status), 'retry', String(status));
		for (const status of [400, 403, 404, 409, 422])
			assert.equal(lc.outcomeForStatus(status), 'refused', String(status));
	});
});

describe('unload batches (pagehide)', () => {
	const bytes = (batch) => new TextEncoder().encode(JSON.stringify(batch)).length;

	test('the pending batch goes unchanged, then the queue behind it under a fresh id', () => {
		const queue = lc.createContinuityQueue(100);
		lc.enqueueSample(queue, tempo(1));
		const pending = lc.takeBatch(queue, 'p', () => 'b-pending');
		lc.enqueueSample(queue, tempo(2));
		lc.enqueueSample(queue, tempo(3));
		const out = lc.unloadBatches(queue, 'p', lc.KEEPALIVE_BUDGET_BYTES, () => 'b-unload');
		assert.equal(out.length, 2);
		assert.equal(out[0], pending, 'same batch, same id: an in-flight copy is stored once');
		assert.deepEqual(
			out[1].samples.map((s) => s.t_link_us),
			[2, 3],
			'the samples queued behind it go too'
		);
		assert.equal(out[1].batch_id, 'b-unload');
		assert.equal(out[1].dropped, 0, 'control: nothing dropped when it all fits');
		assert.equal(queue.pending, null);
		assert.equal(queue.samples.length, 0);
	});

	test('a backlog over the keepalive budget is cut to fit and the rest is reported dropped', () => {
		const queue = lc.createContinuityQueue(20_000);
		for (let t = 1; t <= 3000; t += 1) lc.enqueueSample(queue, tempo(t));
		const out = lc.unloadBatches(queue, 'p', lc.KEEPALIVE_BUDGET_BYTES, () => 'b');
		const total = out.reduce((sum, batch) => sum + bytes(batch), 0);
		assert.ok(total <= lc.KEEPALIVE_BUDGET_BYTES, `unload bodies ${total} B exceed the budget`);
		const sent = out.reduce((sum, batch) => sum + batch.samples.length, 0);
		const dropped = out.reduce((sum, batch) => sum + batch.dropped, 0);
		assert.ok(sent > 0 && dropped > 0);
		assert.equal(sent + dropped, 3000, 'every sample is either sent or counted');
	});

	test('a pending batch that leaves no room for the next one yields and is counted, all within budget', () => {
		const queue = lc.createContinuityQueue(5000);
		for (let t = 1; t <= 600; t += 1) lc.enqueueSample(queue, tempo(t));
		const pending = lc.takeBatch(queue, 'p', () => 'b-pending');
		lc.enqueueSample(queue, tempo(9999));
		const budget = bytes(pending) + 20; // pending alone fits, pending + any second batch does not
		const out = lc.unloadBatches(queue, 'p', budget, () => 'b-unload');
		const total = out.reduce((sum, batch) => sum + bytes(batch), 0);
		assert.ok(total <= budget, `bodies ${total} B exceed the ${budget} B budget`);
		assert.ok(!out.includes(pending), 'the pending batch yielded');
		const sent = out.reduce((sum, batch) => sum + batch.samples.length, 0);
		const dropped = out.reduce((sum, batch) => sum + batch.dropped, 0);
		assert.equal(sent + dropped, 601, 'every sample is either sent or counted');
	});
});

describe('continuity samples', () => {
	test('phase, tempo and drop need Link time; a gap does not', () => {
		const fields = { role: 'following', lockState: 'locked', deck: 1, bpm: 124, errorMs: -2.5 };
		assert.equal(lc.phaseSample(stamp(null), fields), null);
		assert.equal(lc.tempoSample(stamp(null), 'tempo_proposed', 124, 1), null);
		assert.equal(
			lc.dropSample(stamp(null), { from: 'normal', to: 'held', dropKind: 'link_peers', bpm: 124 }),
			null
		);
		const gap = lc.gapSample(stamp(null), 'xrun', 'error', '3 xruns');
		assert.equal(gap.kind, 'gap');
		assert.equal(gap.t_link_us, null);
		const phase = lc.phaseSample({ t_link_us: 1_000_000.6, session_beat: 2 }, fields);
		assert.deepEqual(phase, {
			kind: 'phase',
			t_link_us: 1_000_001,
			session_beat: 2,
			role: 'following',
			lock_state: 'locked',
			deck: 1,
			bpm: 124,
			error_ms: -2.5
		});
	});

	test('a non-finite number is refused loudly, never sent', () => {
		assert.throws(() => lc.tempoSample(stamp(1), 'tempo_seen', Number.NaN, null), RangeError);
		assert.throws(
			() =>
				lc.phaseSample(stamp(1), {
					role: 'on_air',
					lockState: 'locked',
					deck: 1,
					bpm: 124,
					errorMs: Infinity
				}),
			RangeError
		);
	});

	test('audible gap = a gap kind at error severity (warn xrun is not)', () => {
		assert.equal(lc.isAudibleGap({ kind: 'xrun', severity: 'error' }), true);
		assert.equal(lc.isAudibleGap({ kind: 'audio-output-dead', severity: 'error' }), true);
		assert.equal(lc.isAudibleGap({ kind: 'xrun', severity: 'warn' }), false);
		assert.equal(lc.isAudibleGap({ kind: 'transport-schedule', severity: 'error' }), false);
	});

	// requirement: LINKCONST-01
	test('the TS gap kinds are gap_perf_kinds from the one JSON source the engine reads', () => {
		const source = JSON.parse(
			readFileSync(
				fileURLToPath(new URL('../../../../shared/link_constants.json', import.meta.url)),
				'utf8'
			)
		);
		assert.ok(source.gap_perf_kinds.length >= 3, 'control: the source lists the kinds');
		assert.deepEqual([...lc.GAP_PERF_KINDS], source.gap_perf_kinds);
	});
});

describe('live recorder flush', () => {
	test('a 503 keeps the batch; the next flush sends the same samples and dropped', async () => {
		const posts = [];
		let status = 503;
		globalThis.fetch = async (request) => {
			const url = new URL(request.url);
			assert.equal(url.pathname, '/api/v1/link/continuity/samples');
			const body = await request.json();
			posts.push(body);
			if (status !== 202)
				return new Response(JSON.stringify({ detail: 'engine busy' }), {
					status,
					headers: { 'content-type': 'application/json' }
				});
			return new Response(
				JSON.stringify({ accepted: body.samples.length, seq_head: body.samples.length }),
				{ status: 202, headers: { 'content-type': 'application/json' } }
			);
		};
		live.startLinkContinuity({ linkNowUs: () => 5_000_000, sessionBeatAt: (us) => us / 500_000 });
		try {
			live.noteLinkTempo('tempo_proposed', 126, 1);
			live.noteLinkDrop({ from: 'normal', to: 'held', dropKind: 'link_peers', bpm: 126 });
			await live._flushLinkContinuityForTests();
			assert.equal(posts.length, 1);
			assert.match(live.linkContinuity.lastError, /retrying/);
			assert.equal(live.linkContinuity.queued, 2, 'the failed batch is still held');
			status = 202;
			await live._flushLinkContinuityForTests();
			assert.equal(posts.length, 2);
			assert.deepEqual(posts[1], posts[0], 'the retry is the same batch');
			assert.deepEqual(
				posts[1].samples.map((s) => s.kind),
				['tempo_proposed', 'drop']
			);
			assert.equal(posts[1].page_id, live.linkContinuity.pageId);
			assert.equal(live.linkContinuity.accepted, 2);
			assert.equal(live.linkContinuity.queued, 0);
			assert.equal(live.linkContinuity.lastError, null);
		} finally {
			live.stopLinkContinuity();
		}
	});

	test('stop during an in-flight POST still sends what queued behind it', async () => {
		const posts = [];
		let release;
		const firstAnswered = new Promise((resolve) => (release = resolve));
		globalThis.fetch = async (request) => {
			const body = await request.json();
			posts.push(body);
			if (posts.length === 1) await firstAnswered;
			return new Response(
				JSON.stringify({ accepted: body.samples.length, seq_head: posts.length, replayed: false }),
				{ status: 202, headers: { 'content-type': 'application/json' } }
			);
		};
		live.startLinkContinuity({ linkNowUs: () => 5_000_000, sessionBeatAt: (us) => us / 500_000 });
		live.noteLinkTempo('tempo_proposed', 126, 1);
		const inFlight = live._flushLinkContinuityForTests();
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(posts.length, 1, 'the first POST is in flight');
		live.noteLinkDrop({ from: 'held', to: 'solo', dropKind: 'link_peers', bpm: 126 });
		live.stopLinkContinuity(); // its last flush finds the POST in flight
		release();
		await inFlight;
		for (let i = 0; i < 20 && posts.length < 2; i += 1)
			await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(
			posts.length,
			2,
			'the held -> solo sample must not be stranded behind the in-flight POST'
		);
		assert.deepEqual(
			posts[1].samples.map((s) => [s.kind, s.phase_to]),
			[['drop', 'solo']]
		);
		assert.notEqual(posts[1].batch_id, posts[0].batch_id);
		assert.equal(live.linkContinuity.queued, 0);
	});

	test('pagehide hands the queue to the browser as a keepalive POST', async () => {
		const posts = [];
		globalThis.fetch = async (request) => {
			posts.push({ keepalive: request.keepalive, body: await request.json() });
			return new Response(JSON.stringify({ accepted: 1, seq_head: 1, replayed: false }), {
				status: 202,
				headers: { 'content-type': 'application/json' }
			});
		};
		live.startLinkContinuity({ linkNowUs: () => 5_000_000, sessionBeatAt: (us) => us / 500_000 });
		try {
			live.noteLinkTempo('tempo_applied', 126, 1);
			live._pageHideLinkContinuityForTests();
			for (let i = 0; i < 20 && posts.length < 1; i += 1)
				await new Promise((r) => setTimeout(r, 0));
			assert.equal(posts.length, 1, 'the queued sample left with the page');
			assert.equal(posts[0].keepalive, true, 'only a keepalive request outlives the page');
			assert.deepEqual(
				posts[0].body.samples.map((s) => s.kind),
				['tempo_applied']
			);
		} finally {
			live.stopLinkContinuity();
		}
	});

	test('a failed pagehide POST on a page restored from bfcache is reported as dropped', async () => {
		const posts = [];
		let fail = true;
		globalThis.fetch = async (request) => {
			const body = await request.json();
			if (fail) throw new TypeError('keepalive request failed');
			posts.push(body);
			return new Response(
				JSON.stringify({ accepted: body.samples.length, seq_head: 1, replayed: false }),
				{ status: 202, headers: { 'content-type': 'application/json' } }
			);
		};
		live.startLinkContinuity({ linkNowUs: () => 5_000_000, sessionBeatAt: (us) => us / 500_000 });
		try {
			live.noteLinkTempo('tempo_applied', 126, 1);
			live.noteLinkTempo('tempo_seen', 126, 1);
			live._pageHideLinkContinuityForTests();
			for (let i = 0; i < 20; i += 1) await new Promise((r) => setTimeout(r, 0));
			fail = false; // the page came back (pageshow persisted); the engine is reachable again
			await live._flushLinkContinuityForTests();
			assert.equal(posts.length, 1);
			assert.equal(
				posts[0].dropped,
				2,
				'the two samples the failed unload POST carried are a reported hole'
			);
		} finally {
			live.stopLinkContinuity();
		}
	});

	test('a flush whose batch pagehide took over settles cleanly when the page comes back', async () => {
		let release;
		const held = new Promise((resolve) => (release = resolve));
		let n = 0;
		globalThis.fetch = async (request) => {
			const body = await request.json();
			n += 1;
			if (n === 1) await held; // the normal flush's POST stays in flight
			return new Response(
				JSON.stringify({ accepted: body.samples.length, seq_head: n, replayed: n > 1 }),
				{ status: 202, headers: { 'content-type': 'application/json' } }
			);
		};
		live.startLinkContinuity({ linkNowUs: () => 5_000_000, sessionBeatAt: (us) => us / 500_000 });
		try {
			const acceptedBefore = live.linkContinuity.accepted;
			live.noteLinkTempo('tempo_seen', 126, 1);
			const inFlight = live._flushLinkContinuityForTests();
			await new Promise((r) => setTimeout(r, 0));
			live._pageHideLinkContinuityForTests(); // takes the pending batch for its keepalive
			release(); // restored from bfcache: the original POST settles now
			await inFlight; // must not throw
			assert.equal(live.linkContinuity.lastError, null);
			assert.equal(live.linkContinuity.accepted - acceptedBefore, 1);
		} finally {
			live.stopLinkContinuity();
		}
	});

	test('control: nothing is recorded while no session runs', async () => {
		const before = live.linkContinuity.queued;
		live.noteLinkTempo('tempo_proposed', 126, 1);
		assert.equal(live.linkContinuity.queued, before);
	});
});
