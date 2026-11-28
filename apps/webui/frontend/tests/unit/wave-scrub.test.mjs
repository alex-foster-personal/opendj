import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let createLatestSeekDispatcher;
let waveClickTargetMs;
let waveClickSeekMs;
let waveDragTargetMs;
let waveGestureZoomView;
let snapWaveTargetMs;
let waveSnapModeFromModifiers;

// 4/4, 128 BPM: downbeats every ~1.875s (0, 1.875, 3.75, ...), every other
// real beat at ~0.469s spacing.
const SNAP_GRID = [
	{ n: 1, bpm: 128, t: 0.0 },
	{ n: 2, bpm: 128, t: 0.469 },
	{ n: 3, bpm: 128, t: 0.938 },
	{ n: 4, bpm: 128, t: 1.406 },
	{ n: 1, bpm: 128, t: 1.875 },
	{ n: 2, bpm: 128, t: 2.344 },
	{ n: 3, bpm: 128, t: 2.813 },
	{ n: 4, bpm: 128, t: 3.281 },
	{ n: 1, bpm: 128, t: 3.75 }
];

before(async () => {
	({
		createLatestSeekDispatcher,
		waveClickTargetMs,
		waveClickSeekMs,
		waveDragTargetMs,
		waveGestureZoomView,
		snapWaveTargetMs,
		waveSnapModeFromModifiers
	} = await loadTypeScriptModule('src/lib/components/rb/wave/wave-scrub.ts'));
});

// ------------------------------------------------------------------ snap modes

test('waveSnapModeFromModifiers (WAVE-SEEK-01): no modifier follows quantize, shift alone is exact, cmd+shift is beat', () => {
	assert.equal(waveSnapModeFromModifiers({ shiftKey: false, metaKey: false }, true), 'beat');
	assert.equal(waveSnapModeFromModifiers({ shiftKey: false, metaKey: false }, false), 'exact');
	assert.equal(waveSnapModeFromModifiers({ shiftKey: false, metaKey: true }, true), 'beat');
	assert.equal(waveSnapModeFromModifiers({ shiftKey: true, metaKey: false }, true), 'exact');
	assert.equal(waveSnapModeFromModifiers({ shiftKey: true, metaKey: true }, false), 'beat');
});

test('snapWaveTargetMs "downbeat" snaps a scrub target to the nearest bar downbeat', () => {
	// 1.0s is nearer downbeat 1.875 than 0.0? distance 1.0 vs 0.875 -> nearest is 1.875.
	assert.equal(snapWaveTargetMs(1000, SNAP_GRID, 'downbeat'), 1875);
	// 0.3s is nearer downbeat 0.0 than 1.875.
	assert.equal(snapWaveTargetMs(300, SNAP_GRID, 'downbeat'), 0);
});

test('snapWaveTargetMs "exact" (Shift held) never snaps, returning the raw target unchanged', () => {
	assert.equal(snapWaveTargetMs(1000, SNAP_GRID, 'exact'), 1000);
	assert.equal(snapWaveTargetMs(1000, null, 'exact'), 1000);
});

test('snapWaveTargetMs "beat" (Cmd+Shift held) snaps to any real beat, not only a downbeat', () => {
	// 0.5s is nearer the n=2 beat at 0.469 than the downbeat at 0.0 or 1.875.
	assert.equal(snapWaveTargetMs(500, SNAP_GRID, 'beat'), 469);
	assert.equal(snapWaveTargetMs(500, SNAP_GRID, 'downbeat'), 0);
});

test('snapWaveTargetMs falls back to the raw target rather than throwing when no usable beatgrid exists', () => {
	assert.equal(snapWaveTargetMs(1000, null, 'downbeat'), 1000);
	assert.equal(snapWaveTargetMs(1000, undefined, 'downbeat'), 1000);
	assert.equal(
		snapWaveTargetMs(1000, [], 'downbeat'),
		1000,
		'an empty grid fails validateBeatGrid gracefully'
	);
	// No n===1 downbeat at all in this (otherwise valid) grid.
	const noDownbeat = [
		{ n: 2, bpm: 128, t: 0.1 },
		{ n: 3, bpm: 128, t: 0.57 }
	];
	assert.equal(snapWaveTargetMs(1000, noDownbeat, 'downbeat'), 1000);
});

test('waveform click seeks the engine to the track time beneath the pointer', () => {
	assert.equal(
		waveClickTargetMs({
			centerPositionMs: 60_000,
			pointerX: 300,
			widthPx: 400,
			durationMs: 180_000,
			windowSeconds: 24,
			playheadFrac: 0.5
		}),
		66_000
	);
});

test('[if] a drag crosses 120 to 60 BPM with a held 16-bar window [then] drag and paint share one scale [else stop]', async () => {
	const zoomView = await loadTypeScriptModule('src/lib/rb/wave-zoom-view.ts');
	const TEMPO_GRID = [
		...Array.from({ length: 64 }, (_, i) => ({ n: (i % 4) + 1, bpm: 120, t: i * 0.5 })),
		...Array.from({ length: 88 }, (_, i) => ({ n: (i % 4) + 1, bpm: 60, t: 32 + i }))
	];
	const ref = {
		id: 1,
		loaded: true,
		isMaster: true,
		bpm: 120,
		pitch: 1,
		durationMs: 120_000,
		positionMs: 0
	};
	const liveAt = (ms) => {
		const r = zoomView.waveZoomRefAt(ref, ms, TEMPO_GRID);
		const windowS = zoomView.waveZoomWindowS('16', r);
		return { windowS, frac: zoomView.wavePlayheadFrac('center', windowS, r) };
	};
	const widthPx = 800;
	const originMs = 30_000;
	const heldWindowS = liveAt(originMs).windowS;
	const downX = 700;
	const upX = 100;
	const releaseMs = waveDragTargetMs({
		originPositionMs: originMs,
		originClientX: downX,
		clientX: upX,
		widthPx,
		durationMs: ref.durationMs,
		windowSeconds: heldWindowS * ref.pitch
	});
	const painted = waveGestureZoomView(liveAt(releaseMs), heldWindowS);
	const underPainted = waveClickSeekMs({
		centerPositionMs: releaseMs,
		pointerX: upX,
		widthPx,
		durationMs: ref.durationMs,
		windowSeconds: painted.windowS * ref.pitch,
		playheadFrac: painted.frac,
		beats: null,
		mode: 'exact'
	});
	const underLiveRelease = waveClickSeekMs({
		centerPositionMs: releaseMs,
		pointerX: upX,
		widthPx,
		durationMs: ref.durationMs,
		windowSeconds: liveAt(releaseMs).windowS * ref.pitch,
		playheadFrac: painted.frac,
		beats: null,
		mode: 'exact'
	});
	const grabbedMs = waveClickSeekMs({
		centerPositionMs: originMs,
		pointerX: downX,
		widthPx,
		durationMs: ref.durationMs,
		windowSeconds: heldWindowS * ref.pitch,
		playheadFrac: liveAt(originMs).frac,
		beats: null,
		mode: 'exact'
	});
	assert.equal(releaseMs, 54_000);
	assert.equal(painted.windowS, heldWindowS);
	assert.ok(Math.abs(underPainted - grabbedMs) <= 1, 'grabbed point stays under the pointer');
	assert.ok(
		Math.abs(underPainted - underLiveRelease) > 1_000,
		'a stretched live window would slip the pointer'
	);
	assert.ok(
		liveAt(releaseMs).windowS > heldWindowS,
		'live preview window would stretch without the hold'
	);
});

test('[if] a click uses the same window the row paints [then] it lands on the time under the pointer [else stop]', () => {
	const widthPx = 1000;
	const windowSeconds = 300;
	const playheadFrac = 0.83;
	const centerMs = 250_000;
	const pointerX = 830;
	assert.equal(
		waveClickSeekMs({
			centerPositionMs: centerMs,
			pointerX,
			widthPx,
			durationMs: 300_000,
			windowSeconds,
			playheadFrac,
			beats: null,
			mode: 'exact'
		}),
		centerMs,
		'click math through the painted view lands on the visible playhead column'
	);
});

test('dragging the scrolling waveform uses direct manipulation around a frozen engine position', () => {
	const common = {
		originPositionMs: 60_000,
		originClientX: 200,
		widthPx: 400,
		durationMs: 180_000,
		windowSeconds: 24
	};
	assert.equal(waveDragTargetMs({ ...common, clientX: 300 }), 54_000);
	assert.equal(waveDragTargetMs({ ...common, clientX: 100 }), 66_000);
});

test('waveform seek targets clamp to the real track boundaries and reject invalid geometry', () => {
	assert.equal(
		waveDragTargetMs({
			originPositionMs: 1_000,
			originClientX: 0,
			clientX: 400,
			widthPx: 400,
			durationMs: 180_000,
			windowSeconds: 24
		}),
		0
	);
	assert.equal(
		waveClickTargetMs({
			centerPositionMs: 179_000,
			pointerX: 400,
			widthPx: 400,
			durationMs: 180_000,
			windowSeconds: 24,
			playheadFrac: 0.5
		}),
		180_000
	);
	assert.throws(
		() =>
			waveDragTargetMs({
				originPositionMs: 1_000,
				originClientX: 0,
				clientX: 1,
				widthPx: 0,
				durationMs: 180_000,
				windowSeconds: 24
			}),
		/widthPx must be finite and positive/
	);
});

test('[if] drag coalescing only stamps the release [then] dispatcher forwards pressT0Ms once [else stop]', async () => {
	const stamps = [];
	const dispatcher = createLatestSeekDispatcher(async (positionMs, pressT0Ms) => {
		stamps.push({ positionMs, pressT0Ms });
	});
	await dispatcher.request(12_000);
	await dispatcher.request(24_000, 99);
	assert.deepEqual(stamps, [
		{ positionMs: 12_000, pressT0Ms: undefined },
		{ positionMs: 24_000, pressT0Ms: 99 }
	]);
});

test('latest seek dispatcher never drops the release target while an earlier seek is in flight', async () => {
	const calls = [];
	const releases = [];
	const dispatcher = createLatestSeekDispatcher(async (positionMs) => {
		calls.push(positionMs);
		await new Promise((resolve) => releases.push(resolve));
	});

	const first = dispatcher.request(60_000);
	dispatcher.request(54_000);
	const release = dispatcher.request(48_000);
	assert.deepEqual(calls, [60_000]);

	releases.shift()();
	await new Promise((resolve) => setImmediate(resolve));
	assert.deepEqual(calls, [60_000, 48_000]);

	releases.shift()();
	await Promise.all([first, release]);
	assert.equal(dispatcher.pending, false);
});

test('latest seek dispatcher clears pending after rejection and accepts a later request', async () => {
	const calls = [];
	const releases = [];
	let dispatchCount = 0;
	const dispatcher = createLatestSeekDispatcher(async (positionMs) => {
		calls.push(positionMs);
		dispatchCount += 1;
		if (dispatchCount === 1) {
			await new Promise((resolve) => releases.push(resolve));
			throw new Error('seek rejected');
		}
	});
	const first = dispatcher.request(60_000);
	assert.equal(dispatcher.pending, true);

	dispatcher.request(48_000);
	assert.equal(dispatcher.pending, true);

	releases.shift()();
	await assert.rejects(first, /seek rejected/);
	assert.equal(dispatcher.pending, false);

	const retryRelease = dispatcher.request(42_000);
	await retryRelease;
	assert.deepEqual(calls, [60_000, 42_000]);
	assert.equal(dispatcher.pending, false);
});
