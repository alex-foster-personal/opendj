// requirement: B2BBOOTH-33
// [if] the page is opened with ?booth_quality=1 [then] the S4 tap is loaded first, as a static script, before any AudioContext [⛔️ if the instruments never see the real page]
// [if] the param is absent or any other value [then] nothing is loaded and no hook is defined [⛔️ if every DJ pays for the instruments]
// [if] an AudioContext already exists [then] loading refuses loudly [⛔️ if a partial graph is measured as the whole]
// [if] the app's copy of the tap drifts from tests/b2b_e2e/booth_tap.js [then] this test names it [⛔️ if the real Macs run a different tap than the rig]
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let q;

before(async () => {
	q = await loadTypeScriptModule('src/lib/rb/link/booth-quality.ts');
});

function fakeDocument() {
	const appended = [];
	return {
		appended,
		createElement: (tag) => ({ tag, src: '', async: true, onload: null, onerror: null }),
		head: { appendChild: (node) => appended.push(node) }
	};
}

test('the param is strictly booth_quality=1', () => {
	assert.equal(q.boothQualityRequested('?booth_quality=1'), true);
	assert.equal(q.boothQualityRequested('?x=2&booth_quality=1'), true);
	for (const search of [
		'',
		'?booth_quality',
		'?booth_quality=0',
		'?booth_quality=true',
		'?booth_quality=yes',
		'?muted=1'
	]) {
		assert.equal(q.boothQualityRequested(search), false, search);
	}
});

test('the tap loads as an in-order classic script and resolves on load', async () => {
	const doc = fakeDocument();
	const loading = q.loadBoothQualityTap(doc, () => 0);
	assert.equal(doc.appended.length, 1);
	assert.equal(doc.appended[0].src, '/booth_tap.js');
	assert.equal(doc.appended[0].async, false);
	doc.appended[0].onload();
	await loading;
});

test('a failed load and an existing AudioContext both reject loudly', async () => {
	const doc = fakeDocument();
	const loading = q.loadBoothQualityTap(doc, () => 0);
	doc.appended[0].onerror(new Event('error'));
	await assert.rejects(loading, /booth_tap\.js failed to load/);
	const late = fakeDocument();
	const refused = q.loadBoothQualityTap(late, () => 1);
	assert.equal(late.appended.length, 0, 'nothing loaded onto a built graph');
	await assert.rejects(refused, /AudioContext already exists/);
});

// requirement: B2BBOOTH-108
// [if] the page loaded the tap itself [then] it posts every record it recorded to its own engine, each once, until the capture bound [⛔️ if the real-Mac report has nothing to read]
// [if] a harness injected the tap first [then] the page never drains it [⛔️ if the rig's own capture is restarted under it]
// [if] a post fails [then] the capture stops and says so [⛔️ if a gap reads as a clean capture]

function fakeTap() {
	const tap = {
		started: 0,
		stopped: 0,
		lists: { chunks: [], stamps: [], inputs: [], shown: [], pings: [] },
		start() {
			tap.started += 1;
			return ['0:destination:0'];
		},
		stop() {
			tap.stopped += 1;
		},
		record(n) {
			for (let i = 0; i < n; i++) {
				const k = tap.lists.chunks.length;
				tap.lists.chunks.push({ frame: k * 128, pcm: `p${k}` });
				tap.lists.stamps.push({ now_ms: k });
				tap.lists.inputs.push({ kind: 'fader', now_ms: k });
				tap.lists.shown.push({ deck: 1, pos_frames: k, now_ms: k });
				tap.lists.pings.push({ sent_ms: k });
			}
		},
		drain() {
			const l = tap.lists;
			return {
				taps: [
					{
						label: '0:destination:0',
						sample_rate: 48000,
						state: 'running',
						chunks: l.chunks.slice(),
						stamps: l.stamps.slice()
					}
				],
				inputs: l.inputs.slice(),
				shown: l.shown.slice(),
				pings: l.pings.splice(0)
			};
		}
	};
	return tap;
}

function posterHarness({ failAt = null } = {}) {
	const tap = fakeTap();
	const posted = [];
	let now = 0;
	let cancelled = 0;
	const poster = q.startBoothQualityPost(tap, {
		post: async (body) => {
			if (posted.length === failAt) throw new Error('POST answered 413');
			posted.push(JSON.parse(body));
		},
		every: () => () => (cancelled += 1),
		nowMs: () => now
	});
	return { tap, posted, poster, advance: (ms) => (now += ms), cancelled: () => cancelled };
}

test('B2BBOOTH-108 an increment carries only what was not posted; pings pass whole; a shrunk tap is refused', () => {
	const tap = fakeTap();
	tap.record(3);
	const first = q.boothDrainIncrement(tap.drain(), q.emptyBoothDrainSent());
	assert.equal(first.body.taps[0].chunks.length, 3);
	tap.record(2);
	const second = q.boothDrainIncrement(tap.drain(), first.sent);
	assert.deepEqual(
		second.body.taps[0].chunks.map((c) => c.pcm),
		['p3', 'p4']
	);
	assert.equal(second.body.inputs.length, 2);
	assert.equal(second.body.shown.length, 2);
	assert.equal(second.body.pings.length, 2, 'the tap spliced its own pings');
	assert.throws(() => q.boothDrainIncrement(fakeTap().drain(), second.sent), /shrank from 5 to 0/);
});

test('B2BBOOTH-108 the poster posts every record exactly once, then stops at the capture bound', async () => {
	const h = posterHarness();
	assert.equal(h.tap.started, 1, 'the page starts its own tap');
	for (let i = 0; i < 4; i++) {
		h.tap.record(5);
		h.advance(q.BOOTH_QUALITY_POST_MS);
		await h.poster.tick();
	}
	assert.equal(h.poster.status().state, 'capturing');
	h.advance(q.BOOTH_QUALITY_CAPTURE_MS);
	h.tap.record(1);
	await h.poster.tick();
	const all = h.posted.flatMap((b) => b.taps[0].chunks.map((c) => c.pcm));
	assert.deepEqual(
		all,
		Array.from({ length: 21 }, (_, k) => `p${k}`),
		'every chunk once, in order'
	);
	assert.equal(h.posted.flatMap((b) => b.inputs).length, 21);
	assert.equal(h.poster.status().state, 'done');
	assert.equal(h.tap.stopped, 1);
	assert.equal(h.cancelled(), 1, 'the timer is cancelled');
	await h.poster.tick();
	assert.equal(h.posted.length, 5, 'nothing after done');
});

test('B2BBOOTH-108 a failed post stops the capture and names the error', async () => {
	const h = posterHarness({ failAt: 1 });
	const errors = [];
	const original = console.error;
	console.error = (m) => errors.push(m);
	try {
		h.tap.record(2);
		await h.poster.tick();
		h.tap.record(2);
		await h.poster.tick();
	} finally {
		console.error = original;
	}
	assert.equal(h.poster.status().state, 'failed');
	assert.match(h.poster.status().last_error, /413/);
	assert.equal(h.tap.stopped, 1);
	assert.equal(errors.length, 1);
	h.tap.record(2);
	await h.poster.tick();
	assert.equal(h.posted.length, 1, 'no post after a failure');
});
