// requirement: LIBWS-16145
// [if] the focused track's ANLZ entry is ready with a waveform preview [then] the bar draws those
//   deck bands [else stop]
// [if] the entry is missing, loading or an error [then] no bands, so the listing strip stays [else stop]
// [if] focus moves through several rows faster than the delay [then] only the row that settles is
//   fetched [else stop]
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let focusWaveBands;
let createFocusWaveFetcher;
let FOCUS_WAVE_FETCH_DELAY_MS;

before(async () => {
	({ focusWaveBands, createFocusWaveFetcher, FOCUS_WAVE_FETCH_DELAY_MS } =
		await loadTypeScriptModule('src/lib/library/library-focus-wave.ts'));
});

const PREVIEW = { length: 3, low: [0.1, 0.2, 0.3], mid: [0.4, 0.5, 0.6], high: [0.7, 0.8, 0.9] };

test('a ready entry with a waveform preview gives the deck bands', () => {
	const bands = focusWaveBands({
		status: 'ready',
		data: { waveform: { kind: 'tri', preview: PREVIEW } }
	});
	assert.deepEqual(bands, { kind: 'tri', preview: PREVIEW });
});

test('missing, loading, error or waveform-less entries give no bands', () => {
	assert.equal(focusWaveBands(undefined), null);
	assert.equal(focusWaveBands({ status: 'loading', generation: 1 }), null);
	assert.equal(focusWaveBands({ status: 'error', code: 'ANALYSIS_NOT_FOUND' }), null);
	assert.equal(focusWaveBands({ status: 'ready', data: {} }), null);
});

function _fakeTimers() {
	let next = 1;
	const pending = new Map();
	return {
		setTimeout: (fn, ms) => {
			const id = next++;
			pending.set(id, { fn, ms });
			return id;
		},
		clearTimeout: (id) => pending.delete(id),
		runAll: () => {
			for (const [id, { fn }] of [...pending]) {
				pending.delete(id);
				fn();
			}
		},
		delays: () => [...pending.values()].map((p) => p.ms)
	};
}

test('a burst of focus changes fetches only the row that settles', () => {
	const timers = _fakeTimers();
	const fetched = [];
	const fetcher = createFocusWaveFetcher((id) => fetched.push(id), timers);
	fetcher.focus('a');
	fetcher.focus('b');
	fetcher.focus('c');
	assert.deepEqual(timers.delays(), [FOCUS_WAVE_FETCH_DELAY_MS]);
	timers.runAll();
	assert.deepEqual(
		fetched,
		['c'],
		'if a, b were fetched then arrow-key scrolling pays one request per row'
	);
});

test('clearing focus or disposing cancels the pending fetch', () => {
	const timers = _fakeTimers();
	const fetched = [];
	const fetcher = createFocusWaveFetcher((id) => fetched.push(id), timers);
	fetcher.focus('a');
	fetcher.focus(null);
	timers.runAll();
	fetcher.focus('b');
	fetcher.dispose();
	timers.runAll();
	assert.deepEqual(fetched, []);
});
