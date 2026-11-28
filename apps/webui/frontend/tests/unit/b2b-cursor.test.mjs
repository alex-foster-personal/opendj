// requirement: B2BCURSOR-01
// requirement: B2BCURSOR-02
// requirement: B2BCURSOR-03
// [if] the two screens differ in size [then] a cursor over their deck 1 center lands on my deck 3 center
// [if] my screen has no deck 3 [then] the cursor falls back to their viewport fraction and the tag names their deck
// [if] the peer cursor has not moved for 5 s, left their window, or would land on a modal [then] it is not shown
// [if] the peer poll answers anything but 200 or 403 [then] it is a failure, not "no peer"
// [if] a cursor POST fails with anything but 429 [then] it is reported and not retried
// [if] a send happened under 66 ms ago [then] the next waits out the rest of the interval
// [if] sparse points arrive [then] the interpolator emits in-between points and ends on the target
// [if] frames run [then] the interpolator reuses one frame callback, hands numbers not arrays, and bounds its queue
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';
import { readFileSync } from 'node:fs';

import { loadTypeScriptModule } from './load-typescript.mjs';

/** A source file with its line wraps folded away. The checks below match statements and markup as
 * written; the formatter wraps long lines at main's print width, which is not a behaviour change. */
const readSource = (path, encoding) =>
	String(readFileSync(path, encoding))
		.replace(/\s*\n\s*/g, ' ')
		.replace(/\(\s+/g, '(')
		.replace(/\s+\)/g, ')');

let bc;
let pc;

before(async () => {
	bc = await loadTypeScriptModule('src/lib/rb/link/b2b-cursor.ts');
	pc = await loadTypeScriptModule('src/lib/rb/perfect-cursor.ts');
});

// ---------------------------------------------------------------- mapping

describe('anchor + fraction mapping', () => {
	test('their deck 1 center lands on my deck 3 center on a different-size screen', () => {
		const theirDeck1 = { left: 0, top: 100, width: 640, height: 200 };
		const sent = bc.positionFromPointer('deck-1', theirDeck1, 320, 200, 1280, 800);
		assert.deepEqual(sent, { anchor: 'deck-1', fx: 0.5, fy: 0.5, vx: 0.25, vy: 0.25 });
		const myDeck3 = { left: 900, top: 500, width: 1000, height: 300 };
		const landed = bc.resolvePeerCursor(
			sent,
			'dj-two',
			(a) => (a === 'deck-3' ? myDeck3 : null),
			1920,
			1080
		);
		assert.deepEqual(landed, {
			x: 1400,
			y: 650,
			anchor: 'deck-3',
			fellBack: false,
			tag: 'dj-two - their deck 1'
		});
	});

	test('no deck 3 on my screen falls back to their viewport fraction, tag still names their deck', () => {
		const sent = { anchor: 'deck-1', fx: 0.5, fy: 0.5, vx: 0.25, vy: 0.75 };
		const landed = bc.resolvePeerCursor(sent, null, () => null, 2000, 1000);
		assert.deepEqual(landed, {
			x: 500,
			y: 750,
			anchor: 'viewport',
			fellBack: true,
			tag: 'peer - their deck 1'
		});
		// control: a deck 1 rect on MY screen is never used for their deck 1
		const mine = bc.resolvePeerCursor(
			sent,
			null,
			(a) => (a === 'deck-1' ? { left: 0, top: 0, width: 10, height: 10 } : null),
			2000,
			1000
		);
		assert.equal(mine.anchor, 'viewport');
	});

	test('deck remap is a swap; shared regions map to themselves', () => {
		assert.deepEqual(
			['deck-1', 'deck-2', 'deck-3', 'deck-4', 'mixer', 'browser', 'topbar', 'viewport'].map(
				bc.remapPeerAnchor
			),
			['deck-3', 'deck-4', 'deck-1', 'deck-2', 'mixer', 'browser', 'topbar', 'viewport']
		);
		const landed = bc.resolvePeerCursor(
			{ anchor: 'mixer', fx: 0, fy: 1, vx: 0, vy: 0 },
			'p',
			() => ({ left: 10, top: 20, width: 100, height: 50 }),
			1,
			1
		);
		assert.deepEqual([landed.x, landed.y, landed.tag], [10, 70, 'p']);
	});

	test('outside any region, or a zero-size region, sends viewport fractions clamped to [0, 1]', () => {
		assert.deepEqual(bc.positionFromPointer('viewport', null, 1500, -5, 1000, 500), {
			anchor: 'viewport',
			fx: 1,
			fy: 0,
			vx: 1,
			vy: 0
		});
		assert.equal(
			bc.positionFromPointer('mixer', { left: 0, top: 0, width: 0, height: 10 }, 5, 5, 100, 100)
				.anchor,
			'viewport'
		);
	});

	test('anchorOf picks the first matching selector and the anchor lists match the server', () => {
		assert.equal(
			bc.anchorOf((s) => s === bc.ANCHOR_SELECTORS.mixer),
			'mixer'
		);
		assert.equal(
			bc.anchorOf(() => false),
			'viewport'
		);
		// LINKCONST-01: the one JSON source the engine reads too.
		const source = JSON.parse(
			readSource(new URL('../../../../shared/link_constants.json', import.meta.url), 'utf8')
		);
		assert.deepEqual([...bc.CURSOR_ANCHORS], source.cursor_anchors);
	});
});

// ---------------------------------------------------------------- timing

describe('fade, poll and send timing', () => {
	const cursor = (extra = {}) => ({
		anchor: 'mixer',
		fx: 0,
		fy: 0,
		vx: 0,
		vy: 0,
		visible: true,
		seq: 1,
		age_ms: 0,
		...extra
	});
	const answer = (c, reachable = true) => ({
		peer: { url: 'u', reachable, code: null, message: null },
		machine: 'p',
		cursor: c,
		rtt_ms: 3
	});

	test('shown until 5 s idle, hidden when they left the window or it would land on a modal', () => {
		assert.equal(bc.FADE_AFTER_MS, 5000);
		assert.equal(bc.peerCursorShown(cursor({ age_ms: 4999 }), false), true);
		assert.equal(bc.peerCursorShown(cursor({ age_ms: 5000 }), false), false);
		assert.equal(bc.peerCursorShown(cursor({ visible: false }), false), false);
		assert.equal(bc.peerCursorShown(cursor(), true), false);
		assert.equal(bc.peerCursorShown(null, false), false);
		const modal = { left: 100, top: 100, width: 200, height: 100 };
		assert.equal(bc.pointInRect(150, 150, modal), true);
		assert.equal(bc.pointInRect(100, 200, modal), true, 'edges count');
		assert.equal(bc.pointInRect(99, 150, modal), false);
		assert.equal(bc.pointInRect(150, 201, modal), false);
	});

	test('poll fast while live, slower while faded, slowest with no peer', () => {
		assert.equal(bc.nextPollDelay(answer(cursor())), bc.POLL_MS);
		assert.equal(bc.nextPollDelay(answer(cursor({ age_ms: 6000 }))), bc.POLL_IDLE_MS);
		assert.equal(bc.nextPollDelay(answer(cursor(), false)), bc.POLL_NO_PEER_MS);
		assert.equal(bc.nextPollDelay(null), bc.POLL_NO_PEER_MS);
		assert.ok(bc.POLL_MS >= 100 && bc.POLL_MS <= 333, 'poll inside the 3-10 Hz band');
	});

	test('send throttle: waits out the rest of 66 ms, never negative; unmoved is not a send', () => {
		assert.equal(bc.sendDelay(1000, 1020), 46);
		assert.equal(bc.sendDelay(1000, 2000), 0);
		assert.equal(bc.sendDelay(-Infinity, 5), 0);
		const p = { anchor: 'mixer', fx: 0.1, fy: 0.2, vx: 0, vy: 0 };
		assert.equal(bc.samePosition(p, { ...p }), true);
		assert.equal(bc.samePosition(p, { ...p, fx: 0.11 }), false);
		assert.equal(
			bc.samePosition(p, { ...p, vx: (p.vx + 0.5) % 1 }),
			false,
			'a viewport-only move is still a send'
		);
		assert.equal(bc.samePosition(p, { ...p, vy: (p.vy + 0.5) % 1 }), false);
		assert.equal(bc.samePosition(null, p), false);
	});

	test('the overlay CSS fade length is FADE_DURATION_MS and it honors reduced motion', () => {
		const svelte = readSource(
			new URL('../../src/lib/components/rb/link/B2bPeerCursor.svelte', import.meta.url),
			'utf8'
		);
		assert.equal(bc.FADE_DURATION_MS, 400);
		assert.match(svelte, /style:--peer-cursor-fade="\{FADE_DURATION_MS\}ms"/);
		assert.match(svelte, /transition: opacity var\(--peer-cursor-fade\) ease-out/);
		assert.match(
			svelte,
			/prefers-reduced-motion: reduce\) \{\s*\.peer-cursor \{\s*transition: none/
		);
		assert.match(svelte, /pointer-events: none/);
	});
});

// ---------------------------------------------------------------- interpolator

function fakeClock() {
	const clock = {
		t: 0,
		frames: [],
		timers: [],
		now: () => clock.t,
		requestFrame: (cb) => clock.frames.push(cb),
		cancelFrame: () => {},
		setTimer: (cb, ms) => clock.timers.push({ cb, at: clock.t + ms }),
		clearTimer: () => {}
	};
	return clock;
}

function runFrames(clock, stepMs, until) {
	const callbacks = new Set();
	while (clock.frames.length > 0 && clock.t < until) {
		const cb = clock.frames.shift();
		callbacks.add(cb);
		clock.t += stepMs;
		cb();
	}
	return callbacks;
}

describe('perfect-cursor port', () => {
	test('first point jumps; next point animates through in-between points and ends on target', () => {
		const clock = fakeClock();
		const seen = [];
		const cursor = new pc.PerfectCursor((x, y) => seen.push([x, y]), clock);
		cursor.addPoint(0, 0);
		assert.deepEqual(seen, [[0, 0]]);
		clock.t = 100;
		cursor.addPoint(100, 0);
		runFrames(clock, 16, 1000);
		const xs = seen.slice(1).map(([x]) => x);
		assert.ok(xs.length >= 5, `animated over several frames, got ${xs.length}`);
		assert.ok(
			xs.some((x) => x > 10 && x < 90),
			'emits in-between points'
		);
		assert.ok(Math.abs(xs.at(-1) - 100) < 1e-9, `rests exactly on the target, got ${xs.at(-1)}`);
		for (let i = 1; i < xs.length; i += 1)
			assert.ok(xs[i] >= xs[i - 1] - 1e-9, 'moves forward only on a straight line');
	});

	test('small resting steps move the baseline, so the next glide never starts behind them', () => {
		const clock = fakeClock();
		const seen = [];
		const cursor = new pc.PerfectCursor((x, y) => seen.push([x, y]), clock);
		cursor.addPoint(0, 0);
		for (const x of [3, 6, 9]) {
			clock.t += 100;
			cursor.addPoint(x, 0);
		}
		assert.deepEqual(seen.at(-1), [9, 0]);
		const before = seen.length;
		clock.t += 100;
		cursor.addPoint(100, 0);
		runFrames(clock, 16, 1000);
		const xs = seen.slice(before).map(([x]) => x);
		assert.ok(xs.length >= 2, `the big move animates, got ${xs.length} points`);
		assert.ok(
			Math.min(...xs) >= 9 - 1e-9,
			`glide starts at the last small step, not behind it: min ${Math.min(...xs)}`
		);
		assert.ok(Math.abs(xs.at(-1) - 100) < 1e-9);
	});

	test('reduced motion jumps straight to the point', () => {
		const clock = fakeClock();
		const seen = [];
		const cursor = new pc.PerfectCursor((x, y) => seen.push([x, y]), clock);
		cursor.addPoint(0, 0);
		clock.t = 100;
		cursor.addPoint(50, 60, true);
		assert.deepEqual(seen.at(-1), [50, 60]);
		assert.equal(clock.frames.length, 0, 'no animation frame requested');
	});

	test('one reused frame callback, numbers not arrays, bounded queue over a long burst', () => {
		const clock = fakeClock();
		let calls = 0;
		const cursor = new pc.PerfectCursor((x, y) => {
			assert.equal(typeof x, 'number');
			assert.equal(typeof y, 'number');
			calls += 1;
		}, clock);
		cursor.addPoint(0, 0);
		for (let i = 1; i <= 500; i += 1) {
			clock.t += 100;
			cursor.addPoint(i * 10, (i % 7) * 10);
			assert.ok(cursor.qLength <= 8, 'queue stays bounded');
		}
		const callbacks = runFrames(clock, 16, clock.t + 5000);
		assert.equal(callbacks.size, 1, 'the same frame function every frame (no per-frame closure)');
		assert.ok(calls > 20);
		assert.ok(cursor.count > 64, 'ring wrapped without growing an array');
		assert.equal(cursor.xs.length, 64);
	});
});

describe('peer poll outcome', () => {
	test('200 is an answer and 403 (Link flag off here) is expected', () => {
		assert.equal(bc.peerPollOutcome(200), 'answer');
		assert.equal(bc.peerPollOutcome(403), 'flag-off');
	});
	test('any other status is a failure, never read as an absent peer', () => {
		for (const status of [404, 422, 500, 502, 503])
			assert.equal(bc.peerPollOutcome(status), 'failed');
	});
});

describe('cursor send outcome', () => {
	test('only the 429 rate cap is retried', () => {
		assert.equal(bc.cursorSendOutcome(200), 'sent');
		assert.equal(bc.cursorSendOutcome(429), 'retry');
	});
	test('every other failure is reported, never retried', () => {
		for (const status of [400, 403, 404, 422, 500, 502, 503])
			assert.equal(bc.cursorSendOutcome(status), 'failed');
	});
	test('the overlay sends again when only visibility changed', () => {
		const svelte = readSource(
			new URL('../../src/lib/components/rb/link/B2bPeerCursor.svelte', import.meta.url),
			'utf8'
		);
		assert.match(svelte, /lastSentVisible === visible && samePosition\(lastSent, position\)/);
		assert.match(svelte, /addEventListener\('pointerenter', onPointerMove\)/);
		assert.match(svelte, /removeEventListener\('pointerenter', onPointerMove\)/);
		assert.match(svelte, /if \(!running\) return; \/\/ unmounted while the poll was in flight/);
		assert.match(svelte, /if \(dirty && running\) scheduleSend\(\);/);
		assert.match(
			svelte,
			/if \(reducedMotion && perfect !== null && lastKey !== ''\) perfect\.addPoint\(targetX, targetY, true\);/
		);
		assert.doesNotMatch(svelte, /else dirty = true/);
	});
});

describe('local fade deadline', () => {
	test('msUntilFade counts down from the cursor age and never goes negative', () => {
		assert.equal(bc.msUntilFade({ age_ms: 0 }), bc.FADE_AFTER_MS);
		assert.equal(bc.msUntilFade({ age_ms: 1200 }), bc.FADE_AFTER_MS - 1200);
		assert.equal(bc.msUntilFade({ age_ms: bc.FADE_AFTER_MS + 50 }), 0);
	});
	test('the overlay arms a local fade timer and sends a move made before the first answer', () => {
		const svelte = readSource(
			new URL('../../src/lib/components/rb/link/B2bPeerCursor.svelte', import.meta.url),
			'utf8'
		);
		assert.match(
			svelte,
			/fadeTimer = shown && cursor !== null \? setTimeout\(\(\) => \(shown = false\), msUntilFade\(cursor\)\)/
		);
		assert.match(
			svelte,
			/if \(dirty && next !== null && next\.peer\.url !== null\) scheduleSend\(\);/
		);
	});
});

describe('modal hiding by the rendered point', () => {
	test('pointInAnyRect checks every cached box', () => {
		const rects = [
			{ left: 0, top: 0, width: 10, height: 10 },
			{ left: 100, top: 100, width: 50, height: 50 }
		];
		assert.equal(bc.pointInAnyRect(5, 5, rects), true);
		assert.equal(bc.pointInAnyRect(120, 130, rects), true);
		assert.equal(bc.pointInAnyRect(50, 50, rects), false);
		assert.equal(bc.pointInAnyRect(5, 5, []), false);
	});
	test('the overlay tests the drawn point every frame against rects cached per poll', () => {
		const svelte = readSource(
			new URL('../../src/lib/components/rb/link/B2bPeerCursor.svelte', import.meta.url),
			'utf8'
		);
		assert.match(svelte, /perfect = new PerfectCursor\(placeRendered\)/);
		assert.match(svelte, /modalObserver = new MutationObserver\(queueModalRefresh\)/);
		assert.match(svelte, /modalObserver\?\.disconnect\(\)/);
		assert.match(svelte, /departed = cursor !== null && !cursor\.visible;/);
		assert.match(svelte, /\.peer-cursor\.departed \{\s*transition: none;/);
		assert.match(svelte, /const over = pointInAnyRect\(x, y, modalRects\)/);
		assert.doesNotMatch(
			svelte.slice(
				svelte.indexOf('function placeRendered'),
				svelte.indexOf('function placeRendered') + 600
			),
			/getBoundingClientRect|querySelector/
		);
	});
});

describe('no idle work while nothing is drawn or nobody listens', () => {
	// [if] Link is joined with no peer named [then] a pointermove arms no send timer (one per event otherwise)
	// [if] no peer cursor is drawn [then] a DOM mutation reads no modal boxes (a layout read per mutated frame otherwise)
	test('peerNamed is true only for an answer that names a peer URL', () => {
		const answer = (url) => ({
			peer: { url, reachable: false, code: null, message: null },
			machine: null,
			cursor: null,
			rtt_ms: null
		});
		assert.equal(bc.peerNamed(null), false);
		assert.equal(bc.peerNamed(answer(null)), false);
		assert.equal(bc.peerNamed(answer('http://127.0.0.1:17711')), true);
	});
	test('the overlay arms a send only once a peer is named, and skips modal refreshes while hidden', () => {
		const svelte = readSource(
			new URL('../../src/lib/components/rb/link/B2bPeerCursor.svelte', import.meta.url),
			'utf8'
		);
		const schedule = svelte.slice(
			svelte.indexOf('function scheduleSend'),
			svelte.indexOf('async function flushSend')
		);
		assert.match(
			schedule,
			/if \(sendTimer !== null \|\| inFlight \|\| !peerNamed\(answer\)\) return;/
		);
		const refresh = svelte.slice(
			svelte.indexOf('function queueModalRefresh'),
			svelte.indexOf('function placeRendered')
		);
		assert.match(refresh, /if \(modalRefreshQueued \|\| !running \|\| !shown\) return;/);
	});
});
