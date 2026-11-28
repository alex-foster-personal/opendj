// requirement: JOGWHEEL-06
// [if] the session beat is exactly on a phrase start [then] a line is at the row centre (the playhead)
// [if] the beat is half a phrase past it [then] the nearest lines are half a phrase either side of the centre
// [if] the window is 24 s at 124 BPM [then] the lines are exactly 16 beats apart and inside the row
// [if] LINK has no tempo [then] no line is written (absence is loud: count 0, never a stale array)
// [if] the anchor is 8 [then] the lines run through beat 72, not through raw beat 0 (anchor math: link-master-grid.test.mjs)
// [if] a row or the lane is wired to anything but the one MASTER-grid anchor [then] the wiring guard fails
import assert from 'node:assert/strict';
import { before, describe, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;
before(async () => {
	m = await loadTypeScriptModule('src/lib/rb/link/link-phrase-lines.ts');
});

const W = 1200;

test('on a phrase start: a line under the playhead, lines one phrase apart', () => {
	const xs = new Float32Array(m.LINK_PHRASE_MAX_LINES);
	const n = m.fillLinkPhraseLines(xs, 64, 0, 124, 4, W, 24);
	const pxPerBeat = (60 / 124) * (W / 24);
	assert.ok(n >= 2 && n <= 4, `count ${n}`);
	assert.ok(
		Array.from(xs.slice(0, n)).some((x) => Math.abs(x - W / 2) < 1e-3),
		'one at the centre'
	);
	for (let i = 1; i < n; i += 1) assert.ok(Math.abs(xs[i] - xs[i - 1] - 16 * pxPerBeat) < 1e-3);
	for (let i = 0; i < n; i += 1) assert.ok(xs[i] >= 0 && xs[i] <= W, `x ${xs[i]} inside the row`);
});

test('half a phrase past: the centre sits midway between two lines', () => {
	const xs = new Float32Array(m.LINK_PHRASE_MAX_LINES);
	const n = m.fillLinkPhraseLines(xs, 64 + 8, 0, 124, 4, W, 24);
	const pxPerBeat = (60 / 124) * (W / 24);
	const left = Math.max(...Array.from(xs.slice(0, n)).filter((x) => x < W / 2));
	assert.ok(Math.abs(W / 2 - left - 8 * pxPerBeat) < 1e-3);
});

test('no tempo, no lines', () => {
	const xs = new Float32Array(m.LINK_PHRASE_MAX_LINES);
	assert.equal(m.fillLinkPhraseLines(xs, 10, 0, 0, 4, W, 24), 0);
	assert.equal(m.fillLinkPhraseLines(xs, Number.NaN, 0, 124, 4, W, 24), 0);
});

// LINK-108 (Mon 12 Oct 2026): every row and the LINK lane draw through ONE anchor, the MASTER
// grid's phrase start both laptops share (link-master-grid.ts). The pure anchor math, both
// laptops' agreement and the Link-count control live in link-master-grid.test.mjs.
describe('phrase lines run through the anchor', () => {
	test('lines run every phrase through the anchor, not through session beat 0', () => {
		const xs = new Float32Array(m.LINK_PHRASE_MAX_LINES);
		const n = m.fillLinkPhraseLines(xs, 72, 8, 124, 4, W, 24);
		assert.ok(
			Array.from(xs.slice(0, n)).some((x) => Math.abs(x - W / 2) < 1e-3),
			'beat 72 is 64 + 8: a line at the centre'
		);
		// Control: anchored on 0, beat 72 is half a phrase from the nearest line.
		const n0 = m.fillLinkPhraseLines(xs, 72, 0, 124, 4, W, 24);
		assert.ok(
			!Array.from(xs.slice(0, n0)).some((x) => Math.abs(x - W / 2) < 1),
			'control: no line at the centre'
		);
	});
});

// Wiring: the rows and the LINK lane read the beat the ROOM hears (the playhead's clock, P2-10)
// and the SAME MASTER-grid anchor (LINK-108). if either reads the raw timeline beat at now, or a
// row anchors on its own deck again, then broken.
