// requirement: LINK-104
// requirement: LINK-105
// [if] a self-dismissing bubble is drawn [then] its countdown reads 3, then 2 at 1 s, then 1 at 2 s
// [if] exactly 3 s have passed [then] the bubble closes, and not one millisecond earlier
// [if] the bubble unmounts before 3 s [then] the countdown never closes it
// [if] a question shout arrives [then] it keeps its answer buttons and never closes itself
import assert from 'node:assert/strict';
import { before, describe, mock, test } from 'node:test';
import { readFileSync } from 'node:fs';
import { foldWraps } from './fold-wraps.mjs';

import { loadTypeScriptModule } from './load-typescript.mjs';

let sc;
let bs;
before(async () => {
	sc = await loadTypeScriptModule('src/lib/components/rb/link/shout-countdown.ts');
	bs = await loadTypeScriptModule('src/lib/rb/link/b2b-shout.ts');
});

/** Real setTimeout/clearTimeout, so node's mocked timers drive them. */
const TIMERS = { setTimeout: (cb, ms) => setTimeout(cb, ms), clearTimeout: (h) => clearTimeout(h) };

describe('shout countdown timing (mocked clock)', () => {
	test('reads 3, 2, 1 and closes at exactly 3000 ms', () => {
		mock.timers.enable({ apis: ['setTimeout'] });
		try {
			const ticks = [];
			let doneAt = null;
			let now = 0;
			// The fake clock moves first, so a callback sees the time it fired at.
			const advance = (ms) => {
				now += ms;
				mock.timers.tick(ms);
			};
			sc.startShoutCountdown(
				(left) => ticks.push([now, left]),
				() => (doneAt = now),
				TIMERS
			);
			assert.deepEqual(ticks, [[0, 3]], 'shows 3 the moment it is drawn');
			advance(999);
			assert.deepEqual(ticks.at(-1), [0, 3], 'still 3 at 999 ms');
			advance(1);
			assert.deepEqual(ticks.at(-1), [1000, 2]);
			advance(1000);
			assert.deepEqual(ticks.at(-1), [2000, 1]);
			advance(999);
			assert.equal(doneAt, null, 'not closed at 2999 ms');
			advance(1);
			assert.equal(doneAt, 3000, 'closed at exactly 3000 ms');
			assert.deepEqual(
				ticks.map(([, left]) => left),
				[3, 2, 1]
			);
			assert.equal(sc.SHOUT_AUTO_DISMISS_MS, 3000);
		} finally {
			mock.timers.reset();
		}
	});

	test('cancel before 3 s never closes (control: the same run uncancelled does)', () => {
		mock.timers.enable({ apis: ['setTimeout'] });
		try {
			let cancelledDone = false;
			let liveDone = false;
			const cancel = sc.startShoutCountdown(
				() => {},
				() => (cancelledDone = true),
				TIMERS
			);
			sc.startShoutCountdown(
				() => {},
				() => (liveDone = true),
				TIMERS
			);
			mock.timers.tick(2500);
			cancel();
			mock.timers.tick(5000);
			assert.equal(cancelledDone, false);
			assert.equal(liveDone, true);
		} finally {
			mock.timers.reset();
		}
	});
});

describe('which bubbles close themselves', () => {
	const base = { id: 'a', seq: 1, at_ms: 1, from: 'peter', track: null, open: true };
	test('statement in, answered out: yes; question in, waiting out: no', () => {
		assert.equal(
			bs.bubbleAutoDismisses(
				{ ...base, preset_id: 'sick', text: 'That was siiick', reply: null, needs_reply: false },
				'in'
			),
			true
		);
		assert.equal(
			bs.bubbleAutoDismisses(
				{ ...base, preset_id: 'mix_out', text: 'Mix out now?', reply: null, needs_reply: true },
				'in'
			),
			false
		);
		assert.equal(
			bs.bubbleAutoDismisses(
				{ ...base, preset_id: 'mix_out', text: 'Mix out now?', reply: 'wait', needs_reply: true },
				'out'
			),
			true
		);
		assert.equal(
			bs.bubbleAutoDismisses(
				{ ...base, preset_id: 'mix_out', text: 'Mix out now?', reply: null, needs_reply: true },
				'out'
			),
			false
		);
	});
});

describe('bubble markup', () => {
	const component = foldWraps(
		readFileSync('src/lib/components/rb/link/B2bShoutButton.svelte', 'utf8')
	);
	const countdown = foldWraps(
		readFileSync('src/lib/components/rb/link/ShoutCountdown.svelte', 'utf8')
	);
	test('the countdown sits beside the x on both bubbles and closes through the real routes', () => {
		assert.match(
			component,
			/<ShoutCountdown what="shout" ondone=\{\(\) => closeAtZero\(shout\.id, \(\) => replyToShout\(shout\.id, 'dismiss'\)\)\} \/>\{\/if\}\s*<button class="x"/
		);
		assert.match(
			component,
			/<ShoutCountdown what="reply" ondone=\{\(\) => closeReplyAtZero\(outgoingShown\.id\)\} \/>/
		);
		// Regression: the ack must use the id captured before the bubble hid, never re-read outgoingShown.
		assert.match(
			component,
			/function closeReplyAtZero\(id: string\): void \{\s*closeAtZero\(id, \(\) => ackShout\(id\)\);/
		);
		assert.doesNotMatch(component, /closeAtZero\([^;]*ackShout\(outgoingShown/);
	});
	test('a bubble leaves at zero, and a failed dismiss puts it back (never silently gone)', () => {
		assert.match(component, /closedHere\.add\(id\);/);
		assert.match(component, /catch \(error\) \{\s*closedHere\.delete\(id\);\s*throw error;/);
		assert.match(component, /openIncoming\(feed\)\.filter\(\(s\) => !closedHere\.has\(s\.id\)\)/);
	});
	test('answer buttons render only for a shout that needs a reply', () => {
		assert.match(component, /\{#if shout\.needs_reply\}\s*<div class="replies">/);
	});
	test('the countdown number carries a hover title (house rule)', () => {
		assert.match(
			countdown,
			/data-testid="b2b-shout-countdown"\s*title=\{`This \$\{what\} closes by itself/
		);
	});
});
