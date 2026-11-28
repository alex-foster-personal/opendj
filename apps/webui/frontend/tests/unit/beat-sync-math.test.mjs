import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// Real PQTZ entries captured from the cached ANLZ payload for stable id
// e3f272a118f7c8f610c2d28d2881719d442b0de8.
const REAL_PQTZ_BEATS = [
	{ n: 1, bpm: 127, t: 0.135 },
	{ n: 2, bpm: 127, t: 0.608 },
	{ n: 3, bpm: 127, t: 1.08 },
	{ n: 4, bpm: 127, t: 1.553 },
	{ n: 1, bpm: 127, t: 2.025 },
	{ n: 2, bpm: 127, t: 2.497 },
	{ n: 3, bpm: 127, t: 2.97 },
	{ n: 4, bpm: 127, t: 3.442 }
];

const ACTIVE_LOOP_CAPTURE = new URL(
	'./fixtures/active-loop-pqtz-captured.json',
	import.meta.url
);
const ACTIVE_LOOP_MANIFEST = new URL(
	'./fixtures/active-loop-pqtz-captured.manifest.json',
	import.meta.url
);
const ACTIVE_LOOP_MANIFEST_SHA256 = '726b51aa2418a12048f4efc130458fb93d117aa72b9c5a662d692833d9402bf4';

/** Refuse a rewritten real-input capture before it reaches production math. */
function verifiedActiveLoopPqtzCapture() {
	const manifestBytes = readFileSync(ACTIVE_LOOP_MANIFEST);
	assert.equal(
		createHash('sha256').update(manifestBytes).digest('hex'),
		ACTIVE_LOOP_MANIFEST_SHA256,
		'active-loop PQTZ manifest trust anchor changed'
	);
	const manifest = JSON.parse(manifestBytes.toString('utf8'));
	assert.equal(manifest.schema_version, 1, 'unsupported active-loop PQTZ manifest schema');
	assert.equal(manifest.capture.kind, 'rekordbox-pqtz-window');
	assert.equal(manifest.capture.source, '/api/v1/tracks/5a18a8b4cc6176e788e5e19e021149c61194f654/anlz?points=100');
	const entry = manifest.files['active-loop-pqtz-captured.json'];
	assert.ok(entry, 'active-loop PQTZ capture is missing from its manifest');
	const raw = readFileSync(ACTIVE_LOOP_CAPTURE);
	assert.equal(raw.byteLength, entry.bytes, 'active-loop PQTZ capture byte length drifted');
	assert.equal(
		createHash('sha256').update(raw).digest('hex'),
		entry.sha256,
		'active-loop PQTZ capture checksum drifted'
	);
	const capture = JSON.parse(raw.toString('utf8'));
	assert.equal(capture.track_stable_id, manifest.capture.track_stable_id);
	assert.deepEqual(capture.active_loop, manifest.active_loop);
	return capture;
}

function regularGrid(bpm, beatCount = 12) {
	const beatIntervalSec = 60 / bpm;
	return Array.from({ length: beatCount }, (_, index) => ({
		n: (index % 4) + 1,
		bpm,
		t: index * beatIntervalSec
	}));
}

/** Two tempo regions in one grid, far enough apart that
 * `_windowedIntervalBpm`'s +-32-beat window never blends the region a
 * candidate sits in with the other one. This is what makes an exact-vs-fold
 * head-to-head possible at all: on a constant-BPM grid every candidate beat
 * resolves to the SAME normalization, so `best` and `folded` can never both
 * be populated in one call and "prefers exact" cannot be measured. */
function twoTempoGrid(firstBpm, firstBeats, secondBpm, secondBeats) {
	const beats = [];
	let t = 0;
	for (let index = 0; index < firstBeats + secondBeats; index++) {
		beats.push({ n: (index % 4) + 1, bpm: index < firstBeats ? firstBpm : secondBpm, t });
		t += 60 / (index < firstBeats ? firstBpm : secondBpm);
	}
	return beats;
}

/** Intervals imply `intervalBpm`; PQTZ `bpm` field lies as `fieldBpm`. */
function lyingFieldGrid(intervalBpm, fieldBpm, beatCount = 12) {
	const beatIntervalSec = 60 / intervalBpm;
	return Array.from({ length: beatCount }, (_, index) => ({
		n: (index % 4) + 1,
		bpm: fieldBpm,
		t: index * beatIntervalSec
	}));
}

/** Genuinely constant `trueBpm` grid whose beat times are quantized to the
 * millisecond, exactly like real rekordbox PQTZ data. Each interval then
 * dithers between the two ms values straddling 60/trueBpm, so the mean of the
 * intervals recovers trueBpm while a median snaps to one rounded value. */
function msQuantizedGrid(trueBpm, beatCount = 400) {
	const beatIntervalSec = 60 / trueBpm;
	return Array.from({ length: beatCount }, (_, index) => ({
		n: (index % 4) + 1,
		bpm: trueBpm,
		t: Math.round(index * beatIntervalSec * 1000) / 1000
	}));
}

/** Field stays flat at `fieldBpm` while the TRUE interval tempo ramps
 * linearly from `startBpm` to `endBpm` across the grid - a real sustained
 * tempo change (accelerando/decelerando), not a noisy artifact. */
function sustainedDriftGrid(fieldBpm, startBpm, endBpm, beatCount) {
	const beats = [];
	let t = 0;
	for (let index = 0; index < beatCount; index++) {
		beats.push({ n: (index % 4) + 1, bpm: fieldBpm, t });
		const bpmHere = startBpm + ((endBpm - startBpm) * index) / (beatCount - 1);
		t += 60 / bpmHere;
	}
	return beats;
}

let computeFollowerSyncPlan;
let detectBeatgridIssue;
let isTempoLockedToMaster;
let planTempoRatioRamp;
let playbackBpm;
let pqtzLoopBeatCount;
let quantizeToNearestBeat;
let quantizeToNearestDownbeat;
let nextDownbeatAtOrAfter;
let resolveArmAtPosition;
let armAtContextTime;
let planArm;
let planHotCueTrigger;
let validateBeatGrid;
let BEATGRID_ISSUE_WARN_BPM;
let BEATGRID_ISSUE_ERROR_BPM;
let BEATGRID_ISSUE_MAX_RUN;
let REANCHOR_RAMP_DURATION_SEC;
let REANCHOR_RAMP_STEP_SEC;
let realActiveLoopCapture;

before(async () => {
	({
		computeFollowerSyncPlan,
		detectBeatgridIssue,
		isTempoLockedToMaster,
		planTempoRatioRamp,
		playbackBpm,
		pqtzLoopBeatCount,
		quantizeToNearestBeat,
		quantizeToNearestDownbeat,
		nextDownbeatAtOrAfter,
		resolveArmAtPosition,
		armAtContextTime,
		planArm,
		planHotCueTrigger,
		validateBeatGrid,
		BEATGRID_ISSUE_WARN_BPM,
		BEATGRID_ISSUE_ERROR_BPM,
		BEATGRID_ISSUE_MAX_RUN,
		REANCHOR_RAMP_DURATION_SEC,
		REANCHOR_RAMP_STEP_SEC
	} = await loadTypeScriptModule('src/lib/rb/beat-sync-math.ts'));
	realActiveLoopCapture = verifiedActiveLoopPqtzCapture();
});

test('BeatSyncMax hot-cue placement lands on a real nearest PQTZ downbeat', () => {
	assert.equal(quantizeToNearestDownbeat(REAL_PQTZ_BEATS, 1.8), 2.025);
	assert.equal(quantizeToNearestDownbeat(REAL_PQTZ_BEATS, 1), 0.135);
});

test('nextDownbeatAtOrAfter finds the next real PQTZ downbeat, never the nearest', () => {
	// 1.8 is nearer to the downbeat at 2.025 than 0.135 is, but a mid-bar
	// trigger still has to wait for the one strictly ahead of it.
	assert.equal(nextDownbeatAtOrAfter(REAL_PQTZ_BEATS, 1.8), 2.025);
	// Sitting exactly on a downbeat waits for that same instant, not the next.
	assert.equal(nextDownbeatAtOrAfter(REAL_PQTZ_BEATS, 2.025), 2.025);
	// Just after the last downbeat: no future phase-locked moment is left, so
	// this reports "now" rather than throwing or wrapping to track start.
	assert.equal(nextDownbeatAtOrAfter(REAL_PQTZ_BEATS, 3.442), 3.442);
	assert.equal(nextDownbeatAtOrAfter(REAL_PQTZ_BEATS, 3.5), 3.5);
});

test('nextDownbeatAtOrAfter rejects a grid with no downbeat', () => {
	// A valid grid need not start on a downbeat (n cadence only has to cycle,
	// per validateBeatGrid) - two beats can legitimately span 2,3 with no 1.
	const noDownbeats = [
		{ n: 2, bpm: 127, t: 0 },
		{ n: 3, bpm: 127, t: 0.472 }
	];
	assert.throws(() => nextDownbeatAtOrAfter(noDownbeats, 0), /no downbeat/i);
});

test('planHotCueTrigger fires immediately unless BeatSyncMax, playing and unlooped all hold', () => {
	const armed = planHotCueTrigger(true, true, false, 1.8, REAL_PQTZ_BEATS);
	assert.deepEqual(armed, { kind: 'armed', armAtPositionSec: 2.025 });

	assert.deepEqual(planHotCueTrigger(false, true, false, 1.8, REAL_PQTZ_BEATS), { kind: 'immediate' });
	// Stopped-deck contract (#884): nothing audible to protect, so no wait.
	assert.deepEqual(planHotCueTrigger(true, false, false, 1.8, REAL_PQTZ_BEATS), { kind: 'immediate' });
	// An engaged loop already defines its own tight window; out of scope here.
	assert.deepEqual(planHotCueTrigger(true, true, true, 1.8, REAL_PQTZ_BEATS), { kind: 'immediate' });
});

test('stored active-loop size comes from its exact real PQTZ endpoints, never raw BeatLoopSize', () => {
	assert.equal(
		pqtzLoopBeatCount(
			realActiveLoopCapture.pqtz,
			realActiveLoopCapture.active_loop.in_ms,
			realActiveLoopCapture.active_loop.out_ms
		),
		4
	);
	assert.equal(
		pqtzLoopBeatCount(
			realActiveLoopCapture.pqtz,
			realActiveLoopCapture.active_loop.in_ms + 1,
			realActiveLoopCapture.active_loop.out_ms
		),
		null
	);
	assert.equal(pqtzLoopBeatCount([], 65_486, 67_406), null);
});

test('validateBeatGrid accepts real PQTZ data and a beat at track time zero', () => {
	assert.doesNotThrow(() => validateBeatGrid(REAL_PQTZ_BEATS));
	assert.doesNotThrow(() => validateBeatGrid(regularGrid(120, 2)));
});

test('validateBeatGrid rejects missing, short, and malformed grids explicitly', () => {
	const invalidGrids = [
		undefined,
		[],
		[{ n: 1, bpm: 120, t: 0 }],
		[
			{ n: 1, bpm: 0, t: 0 },
			{ n: 2, bpm: 120, t: 0.5 }
		],
		[
			{ n: 1, bpm: Number.NaN, t: 0 },
			{ n: 2, bpm: 120, t: 0.5 }
		],
		[
			{ n: 1, bpm: 120, t: -0.01 },
			{ n: 2, bpm: 120, t: 0.5 }
		],
		[
			{ n: 1, bpm: 120, t: 0 },
			{ n: 2, bpm: 120, t: Number.POSITIVE_INFINITY }
		],
		[
			{ n: 1, bpm: 120, t: 0.5 },
			{ n: 2, bpm: 120, t: 0.5 }
		],
		[
			{ n: 1, bpm: 120, t: 0.5 },
			{ n: 2, bpm: 120, t: 0.25 }
		],
		[
			{ n: 1, bpm: 120, t: 0 },
			{ n: 3, bpm: 120, t: 0.5 }
		],
		[
			{ n: 0, bpm: 120, t: 0 },
			{ n: 2, bpm: 120, t: 0.5 }
		],
		[
			{ n: 1.5, bpm: 120, t: 0 },
			{ n: 2, bpm: 120, t: 0.5 }
		]
	];

	for (const grid of invalidGrids) {
		assert.throws(() => validateBeatGrid(grid), /beat grid|beat\[\d+\]/i);
	}
});

test('quantizeToNearestBeat returns exact beat time and resolves ties earlier', () => {
	assert.equal(quantizeToNearestBeat(REAL_PQTZ_BEATS, 0), 0.135);
	assert.equal(quantizeToNearestBeat(REAL_PQTZ_BEATS, (0.135 + 0.608) / 2), 0.135);
	assert.equal(quantizeToNearestBeat(REAL_PQTZ_BEATS, 0.59), 0.608);
	assert.equal(quantizeToNearestBeat(REAL_PQTZ_BEATS, 99), 3.442);
});

test('quantizeToNearestBeat fails on an invalid grid or position', () => {
	assert.throws(() => quantizeToNearestBeat([], 1), /beat grid/i);
	assert.throws(() => quantizeToNearestBeat(REAL_PQTZ_BEATS, -1), /positionSec/i);
	assert.throws(() => quantizeToNearestBeat(REAL_PQTZ_BEATS, Number.NaN), /positionSec/i);
});

test('loop callers can snap both endpoints and reject a collapsed range', () => {
	const loopInSec = quantizeToNearestBeat(REAL_PQTZ_BEATS, 0.59);
	const loopOutSec = quantizeToNearestBeat(REAL_PQTZ_BEATS, 1.09);
	assert.equal(loopInSec, 0.608);
	assert.equal(loopOutSec, 1.08);
	assert.equal(loopOutSec > loopInSec, true);

	const collapsedInSec = quantizeToNearestBeat(REAL_PQTZ_BEATS, 0.59);
	const collapsedOutSec = quantizeToNearestBeat(REAL_PQTZ_BEATS, 0.61);
	assert.equal(collapsedOutSec > collapsedInSec, false);
});

test('explicit beat mode consumes one caller-projected master position and preserves phase', () => {
	const plan = computeFollowerSyncPlan({
		masterGrid: regularGrid(120),
		followerGrid: regularGrid(100),
		masterPositionAtSyncSec: 0.925,
		masterTempoRatio: 1.2,
		followerPositionSec: 2.15,
		currentContextTimeSec: 10,
		syncAtContextTimeSec: 10.25,
		minFollowerTempoRatio: 1.3,
		maxFollowerTempoRatio: 1.5,
		mode: 'beat'
	});

	assert.equal(plan.syncAtContextTimeSec, 10.25);
	assert.ok(Math.abs(plan.masterPositionSec - 0.925) < 1e-12);
	assert.equal(plan.masterBeatIndex, 1);
	assert.equal(plan.followerBeatIndex, 3);
	assert.equal(plan.masterBeatNumber, 2);
	assert.ok(Math.abs(plan.beatPhase - 0.85) < 1e-12);
	assert.ok(Math.abs(plan.followerPositionSec - 2.31) < 1e-12);
	assert.ok(Math.abs(plan.followerTempoRatio - 1.44) < 1e-12);
	assert.equal(plan.tempoNormalization, 1);
	assert.equal(plan.mode, 'beat');
});

test('already-playing follower anchoring uses its position projected to the shared sync time', () => {
	const plan = computeFollowerSyncPlan({
		masterGrid: regularGrid(120),
		followerGrid: regularGrid(120),
		masterPositionAtSyncSec: 0.3,
		masterTempoRatio: 1,
		followerPositionSec: 0.65,
		currentContextTimeSec: 20,
		syncAtContextTimeSec: 20.2,
		minFollowerTempoRatio: 0.9,
		maxFollowerTempoRatio: 1.1,
		mode: 'beat'
	});

	assert.equal(plan.followerBeatIndex, 1);
	assert.ok(Math.abs(plan.followerPositionSec - 0.8) < 1e-12);
});

test('synced seek keeps the requested distant PQTZ region while applying master phase', () => {
	const plan = computeFollowerSyncPlan({
		masterGrid: regularGrid(120),
		followerGrid: regularGrid(120),
		masterPositionAtSyncSec: 0.3,
		masterTempoRatio: 1,
		followerPositionSec: 5,
		currentContextTimeSec: 30,
		syncAtContextTimeSec: 30.2,
		minFollowerTempoRatio: 0.9,
		maxFollowerTempoRatio: 1.1,
		mode: 'beat'
	});

	assert.ok(Math.abs(plan.followerPositionSec - 4.8) < 1e-12);
	assert.ok(plan.followerPositionSec > 4.5);
	assert.ok(Math.abs(plan.beatPhase - 0.6) < 1e-12);
});

test('bar mode preserves raw PQTZ beat number and phase 1 through 4 when it locks exactly', () => {
	const masterGrid = regularGrid(120, 20);
	const followerGrid = regularGrid(100, 20);
	const expectedMappings = [];
	const beatPhase = 0.35;

	for (let masterBeatIndex = 0; masterBeatIndex < 4; masterBeatIndex++) {
		const expectedFollowerIndex = 8 + masterBeatIndex;
		const masterBeat = masterGrid[masterBeatIndex];
		const masterPositionAtSyncSec =
			masterBeat.t + beatPhase * (masterGrid[masterBeatIndex + 1].t - masterBeat.t);
		const misleadingFollowerIndex = expectedFollowerIndex + 1;
		const misleadingFollowerPositionSec =
			followerGrid[misleadingFollowerIndex].t +
			beatPhase *
				(followerGrid[misleadingFollowerIndex + 1].t - followerGrid[misleadingFollowerIndex].t);
		const plan = computeFollowerSyncPlan({
			masterGrid,
			followerGrid,
			masterPositionAtSyncSec,
			masterTempoRatio: 1,
			followerPositionSec: misleadingFollowerPositionSec,
			currentContextTimeSec: 10,
			syncAtContextTimeSec: 10.2,
			minFollowerTempoRatio: 1.15,
			maxFollowerTempoRatio: 1.25,
			mode: 'bar'
		});

		const followerBeat = followerGrid[plan.followerBeatIndex];
		const followerIntervalSec = followerGrid[plan.followerBeatIndex + 1].t - followerBeat.t;
		const followerPhase = (plan.followerPositionSec - followerBeat.t) / followerIntervalSec;
		expectedMappings.push([plan.masterBeatNumber, followerBeat.n]);
		assert.equal(plan.mode, 'bar');
		assert.equal(plan.followerBeatIndex, expectedFollowerIndex);
		assert.ok(Math.abs(followerPhase - beatPhase) < 1e-12);
		assert.equal(plan.tempoNormalization, 1);
	}

	assert.deepEqual(expectedMappings, [
		[1, 1],
		[2, 2],
		[3, 3],
		[4, 4]
	]);
});

test('planner rejects an omitted mode instead of hiding a product default', () => {
	assert.throws(
		() =>
			computeFollowerSyncPlan({
				masterGrid: regularGrid(120),
				followerGrid: regularGrid(120),
				masterPositionAtSyncSec: 0.25,
				masterTempoRatio: 1,
				followerPositionSec: 0.25,
				currentContextTimeSec: 1,
				syncAtContextTimeSec: 1.1,
				minFollowerTempoRatio: 0.9,
				maxFollowerTempoRatio: 1.1
			}),
		/mode must be "beat" or "bar", got undefined/i
	);
});

// pin 9bf12adccb45: "remove the beatsync limitation for phase lock - just make
// it happen and accept the funk - still show toast but make it orange warning
// instead of red and blocking."
//
// The limitation was HERE: strict BAR threw rather than folding, so a 100 BPM
// track could not bar-sync to a 200 BPM master at all. It now folds, and the
// engine says so in orange.
//
// - if BAR throws again on a pair whose only anchor is half/double -> broken.
// - if BAR starts folding a pair that HAS an exact anchor -> broken, that is a
//   silent tempo change on a lock that used to be exact.
// - if a ratio no normalization can bring inside the pitch range stops
//   throwing -> broken, that is drift sold as sync.
test('bar mode folds to half/double tempo rather than refusing the lock', () => {
	const cases = [
		{ masterBpm: 200, followerBpm: 100, normalization: 0.5 },
		{ masterBpm: 120, followerBpm: 240, normalization: 2 }
	];

	for (const { masterBpm, followerBpm, normalization } of cases) {
		const plan = computeFollowerSyncPlan({
			masterGrid: regularGrid(masterBpm),
			followerGrid: regularGrid(followerBpm),
			masterPositionAtSyncSec: 0.15,
			masterTempoRatio: 1,
			followerPositionSec: 0.3,
			currentContextTimeSec: 4,
			syncAtContextTimeSec: 4.125,
			minFollowerTempoRatio: 0.95,
			maxFollowerTempoRatio: 1.05,
			mode: 'bar'
		});
		assert.equal(plan.mode, 'bar');
		assert.equal(
			plan.tempoNormalization,
			normalization,
			`${masterBpm} over ${followerBpm} must fold rather than throw`
		);
		assert.ok(
			plan.followerTempoRatio >= 0.95 && plan.followerTempoRatio <= 1.05,
			`folded ratio ${plan.followerTempoRatio} must still sit inside the pitch range`
		);
	}
});

// A blinded reviewer proved the first version of this test vacuous: it used
// regularGrid(120) for both decks, so every candidate beat produced the SAME
// raw ratio and therefore the same normalization, and `best`/`folded` could
// never both be populated. Inverting `foldedBar`'s condition in
// beat-sync-math.ts left it green. It now stages a real head-to-head.
test('bar mode still prefers an exact anchor even when a fold is much nearer', () => {
	// Follower: 160 beats at 240 BPM (t 0..39.75), then 160 at 120 BPM.
	// Master is 120 BPM, and the pitch range admits ONLY normalization 2 in
	// the fast region (0.5 raw, 0.25 halved, 1.0 doubled) and ONLY
	// normalization 1 in the slow one - so region decides fold-vs-exact.
	const followerGrid = twoTempoGrid(240, 160, 120, 160);
	const shared = {
		masterGrid: regularGrid(120, 400),
		masterPositionAtSyncSec: 0.15,
		masterTempoRatio: 1,
		// Deep inside the FAST region, ~30s from the nearest exact anchor.
		followerPositionSec: 30,
		currentContextTimeSec: 4,
		syncAtContextTimeSec: 4.125,
		minFollowerTempoRatio: 0.9,
		maxFollowerTempoRatio: 1.1,
		mode: 'bar'
	};

	// Positive control FIRST: with the slow region removed, the fold really
	// is available and really is the near anchor. Without this the main
	// assertion below could pass because no fold candidate existed at all -
	// which is exactly how the previous version of this test lied.
	const foldOnly = computeFollowerSyncPlan({
		...shared,
		followerGrid: twoTempoGrid(240, 320, 240, 0)
	});
	assert.equal(foldOnly.tempoNormalization, 2, 'the fold candidate must exist for this fixture');
	assert.ok(
		Math.abs(foldOnly.followerPositionSec - 30) < 1,
		`the fold anchor must be the NEAR one (got ${foldOnly.followerPositionSec}s against a ` +
			'follower position of 30s)'
	);

	const plan = computeFollowerSyncPlan({ ...shared, followerGrid });
	assert.equal(plan.mode, 'bar');
	assert.equal(plan.tempoNormalization, 1, 'an exact lock must never be traded for a fold');
	assert.equal(plan.followerTempoRatio, 1);
	// And it really did reach across into the slow region to find it: the
	// fast region ends at 39.75s, so anything at or before that is a fold.
	assert.ok(
		plan.followerPositionSec > 39.75,
		`the exact anchor lives in the slow region past 39.75s, got ${plan.followerPositionSec}s`
	);
	assert.ok(
		Math.abs(plan.followerPositionSec - 30) > 5,
		'the chosen anchor must be the FARTHER one, or distance is still deciding'
	);
});

test('a ratio no normalization can bring inside the pitch range is still refused', () => {
	// 120 over 121 is ~0.992 raw, ~1.983 doubled, ~0.496 halved. None of the
	// three reaches [1.10, 1.20], and no amount of policy can make the fader
	// go there - so this one stays a hard failure rather than becoming a warning.
	assert.throws(
		() =>
			computeFollowerSyncPlan({
				masterGrid: regularGrid(120),
				followerGrid: regularGrid(121),
				masterPositionAtSyncSec: 0.15,
				masterTempoRatio: 1,
				followerPositionSec: 0.3,
				currentContextTimeSec: 4,
				syncAtContextTimeSec: 4.125,
				minFollowerTempoRatio: 1.1,
				maxFollowerTempoRatio: 1.2,
				mode: 'bar'
			}),
		(error) => {
			assert.equal(error instanceof RangeError, true);
			assert.match(error.message, /no phase-capable bar anchor/i);
			assert.match(error.message, /\[1\.1, 1\.2\]/);
			return true;
		}
	);
});
test('tempo normalization is not applied when the raw ratio already fits', () => {
	const plan = computeFollowerSyncPlan({
		masterGrid: regularGrid(120),
		followerGrid: regularGrid(160),
		masterPositionAtSyncSec: 0.375,
		masterTempoRatio: 1,
		followerPositionSec: 0.4,
		currentContextTimeSec: 2,
		syncAtContextTimeSec: 2.125,
		minFollowerTempoRatio: 0.7,
		maxFollowerTempoRatio: 1.55,
		mode: 'beat'
	});

	assert.equal(plan.followerTempoRatio, 0.75);
	assert.equal(plan.tempoNormalization, 1);
});

test('a raw double-tempo ratio is halved only when required by the allowed range', () => {
	const plan = computeFollowerSyncPlan({
		masterGrid: regularGrid(200),
		followerGrid: regularGrid(100),
		masterPositionAtSyncSec: 0.225,
		masterTempoRatio: 1,
		followerPositionSec: 0.3,
		currentContextTimeSec: 2,
		syncAtContextTimeSec: 2.075,
		minFollowerTempoRatio: 0.95,
		maxFollowerTempoRatio: 1.05,
		mode: 'beat'
	});

	assert.equal(plan.followerTempoRatio, 1);
	assert.equal(plan.tempoNormalization, 0.5);
});

test('explicit beat mode doubles a raw half-tempo ratio when required by the allowed range', () => {
	const plan = computeFollowerSyncPlan({
		masterGrid: regularGrid(120),
		followerGrid: regularGrid(240),
		masterPositionAtSyncSec: 0.15,
		masterTempoRatio: 1,
		followerPositionSec: 0.3,
		currentContextTimeSec: 2,
		syncAtContextTimeSec: 2.075,
		minFollowerTempoRatio: 0.95,
		maxFollowerTempoRatio: 1.05,
		mode: 'beat'
	});

	assert.equal(plan.followerTempoRatio, 1);
	assert.equal(plan.tempoNormalization, 2);
});

test('half-time normalization preserves wall time to the next interpreted beat', () => {
	const masterGrid = regularGrid(200);
	const followerGrid = regularGrid(100);
	const plan = computeFollowerSyncPlan({
		masterGrid,
		followerGrid,
		masterPositionAtSyncSec: 0.225,
		masterTempoRatio: 1,
		followerPositionSec: 0.4,
		currentContextTimeSec: 10,
		syncAtContextTimeSec: 10.075,
		minFollowerTempoRatio: 0.95,
		maxFollowerTempoRatio: 1.05,
		mode: 'beat'
	});

	assert.equal(plan.tempoNormalization, 0.5);
	assert.ok(Math.abs(plan.followerPositionSec - 0.225) < 1e-12);
	const masterWallTimeToNextBeat =
		(masterGrid[plan.masterBeatIndex + 1].t - plan.masterPositionSec) / 1;
	const followerInterpretedBoundarySec =
		followerGrid[plan.followerBeatIndex].t +
		0.5 *
			(followerGrid[plan.followerBeatIndex + 1].t -
				followerGrid[plan.followerBeatIndex].t);
	const followerWallTimeToNextBeat =
		(followerInterpretedBoundarySec - plan.followerPositionSec) / plan.followerTempoRatio;
	assert.ok(Math.abs(masterWallTimeToNextBeat - 0.075) < 1e-12);
	assert.ok(Math.abs(followerWallTimeToNextBeat - 0.075) < 1e-12);
});

test('computeFollowerSyncPlan fails explicitly on invalid timing, mode, grid position, or ratio', () => {
	const base = {
		masterGrid: regularGrid(120),
		followerGrid: regularGrid(300),
		masterPositionAtSyncSec: 0.375,
		masterTempoRatio: 1,
		followerPositionSec: 0.4,
		currentContextTimeSec: 2,
		syncAtContextTimeSec: 2.125,
		minFollowerTempoRatio: 0.95,
		maxFollowerTempoRatio: 1.05,
		mode: 'beat'
	};

	assert.throws(() => computeFollowerSyncPlan(base), /tempo ratio/i);
	assert.throws(
		() => computeFollowerSyncPlan({ ...base, syncAtContextTimeSec: 2 }),
		/syncAtContextTimeSec/i
	);
	assert.throws(
		() => computeFollowerSyncPlan({ ...base, masterPositionAtSyncSec: 99 }),
		/master position/i
	);
	assert.throws(
		() => computeFollowerSyncPlan({ ...base, followerPositionSec: 99 }),
		/follower position/i
	);
	assert.throws(() => computeFollowerSyncPlan({ ...base, mode: 'phrase' }), /mode/i);
	assert.throws(
		() => computeFollowerSyncPlan({ ...base, minFollowerTempoRatio: 2 }),
		/tempo ratio range/i
	);
});

test('playback BPM after BAR sync matches master when tag BPM disagrees with PQTZ', () => {
	// Pattaya (grid 124) master vs Proper Education (tag 125, PQTZ 124.72).
	// Tag*pitch showed 124.28 on the follower dial while master stayed 124.00.
	const masterGrid = regularGrid(124, 32);
	const followerGrid = regularGrid(124.72, 32);
	const followerTagBpm = 125;
	const plan = computeFollowerSyncPlan({
		masterGrid,
		followerGrid,
		masterPositionAtSyncSec: 10,
		masterTempoRatio: 1,
		followerPositionSec: 0.02,
		currentContextTimeSec: 0,
		syncAtContextTimeSec: 0.05,
		minFollowerTempoRatio: 0.92,
		maxFollowerTempoRatio: 1.08,
		mode: 'bar'
	});

	const masterPlayback = playbackBpm({
		beats: masterGrid,
		positionSec: plan.masterPositionSec,
		tempoRatio: 1,
		tagBpm: 124
	});
	const followerPlayback = playbackBpm({
		beats: followerGrid,
		positionSec: plan.followerPositionSec,
		tempoRatio: plan.followerTempoRatio,
		tagBpm: followerTagBpm
	});
	const tagTimesPitchBug = followerTagBpm * plan.followerTempoRatio;

	assert.ok(Math.abs(masterPlayback - 124) < 1e-9);
	assert.ok(Math.abs(followerPlayback - masterPlayback) < 1e-9);
	assert.ok(
		Math.abs(tagTimesPitchBug - masterPlayback) > 0.2,
		`regression guard: tag*pitch (${tagTimesPitchBug}) must diverge from locked tempo`
	);
});

test('Beat Sync locks REAL playback rate, not just displayed BPM, on ms-quantized grids', () => {
	// Reproduces the PURA VIDA (130) master + Yotto (126) follower drift: both
	// decks display an identical BPM yet audibly drift apart. rekordbox stores
	// beat `.t` to the millisecond, so each genuinely-constant track's interval
	// dithers between two rounded values. The follower is locked to the
	// master's grid-derived BPM, but each deck's real audio plays its TRUE
	// tempo * its playbackRate - so the follower's real rate must equal the
	// master's real rate, not merely its DISPLAYED BPM. A median tempo estimate
	// biases each deck's grid BPM in an uncorrelated (here opposite) direction,
	// so the real rates diverge ~0.18 BPM even while the dials agree.
	const masterTrueBpm = 130;
	const followerTrueBpm = 126;
	const masterGrid = msQuantizedGrid(masterTrueBpm);
	const followerGrid = msQuantizedGrid(followerTrueBpm);
	const masterTempoRatio = 1; // master at 0.0% pitch, playing native tempo

	const plan = computeFollowerSyncPlan({
		masterGrid,
		followerGrid,
		masterPositionAtSyncSec: 90,
		masterTempoRatio,
		followerPositionSec: 90,
		currentContextTimeSec: 0,
		syncAtContextTimeSec: 0.05,
		minFollowerTempoRatio: 0.84,
		maxFollowerTempoRatio: 1.16,
		mode: 'bar'
	});

	// The ONLY invariant that keeps two decks phase-locked forever: their real
	// emitted tempos (TRUE audio tempo * applied playbackRate) must be equal.
	const masterRealBpm = masterTrueBpm * masterTempoRatio;
	const followerRealBpm = followerTrueBpm * plan.followerTempoRatio;
	assert.ok(
		Math.abs(followerRealBpm - masterRealBpm) < 0.02,
		`real playback rates must match (not just displayed BPM): master=${masterRealBpm} ` +
			`follower=${followerRealBpm}, drift ${(masterRealBpm - followerRealBpm).toFixed(4)} BPM`
	);
});

test('BAR tempo ratio uses beat intervals, not a lying PQTZ bpm field', () => {
	// Proper Education shape: intervals imply ~125, field often says 124.72.
	// Field-based lock (124/124.72) drifts; interval-based (124/125) holds.
	const masterGrid = regularGrid(124, 32);
	const followerGrid = lyingFieldGrid(125, 124.72, 32);
	const plan = computeFollowerSyncPlan({
		masterGrid,
		followerGrid,
		masterPositionAtSyncSec: 10,
		masterTempoRatio: 1,
		followerPositionSec: 0.02,
		currentContextTimeSec: 0,
		syncAtContextTimeSec: 0.05,
		minFollowerTempoRatio: 0.92,
		maxFollowerTempoRatio: 1.08,
		mode: 'bar'
	});

	assert.ok(Math.abs(plan.followerTempoRatio - 124 / 125) < 1e-12);
	assert.ok(Math.abs(plan.followerTempoRatio - 124 / 124.72) > 1e-4);

	const masterPlayback = playbackBpm({
		beats: masterGrid,
		positionSec: plan.masterPositionSec,
		tempoRatio: 1,
		tagBpm: 124
	});
	const followerPlayback = playbackBpm({
		beats: followerGrid,
		positionSec: plan.followerPositionSec,
		tempoRatio: plan.followerTempoRatio,
		tagBpm: 125
	});
	assert.ok(Math.abs(followerPlayback - masterPlayback) < 1e-9);
	// Old field*ratio display path: 124.72*(124/125)=123.722... must not win.
	assert.ok(Math.abs(124.72 * plan.followerTempoRatio - masterPlayback) > 0.2);
});

test('waveform seek near a dirty interval does not yank BAR tempo ratio', () => {
	// One PE-like outlier gap (implied 114 BPM) in an otherwise 125 grid.
	const masterGrid = regularGrid(124, 48);
	const dt = 60 / 125;
	const dtOut = 60 / 114;
	let t = 0;
	const followerGrid = [];
	for (let i = 0; i < 48; i++) {
		followerGrid.push({ n: (i % 4) + 1, bpm: 124.72, t });
		t += i === 20 ? dtOut : dt;
	}
	const planNearOutlier = computeFollowerSyncPlan({
		masterGrid,
		followerGrid,
		masterPositionAtSyncSec: 10,
		masterTempoRatio: 1,
		followerPositionSec: followerGrid[20].t + 0.01,
		currentContextTimeSec: 0,
		syncAtContextTimeSec: 0.05,
		minFollowerTempoRatio: 0.92,
		maxFollowerTempoRatio: 1.08,
		mode: 'bar'
	});
	assert.ok(Math.abs(planNearOutlier.followerTempoRatio - 124 / 125) < 1e-3);
	assert.ok(
		Math.abs(planNearOutlier.followerTempoRatio - 124 / 114) > 0.02,
		'must not lock to the single outlier interval'
	);
});

test('playbackBpm falls back to tag BPM only when the PQTZ grid is missing', () => {
	assert.equal(
		playbackBpm({
			beats: null,
			positionSec: 0,
			tempoRatio: 0.9942270686337396,
			tagBpm: 125
		}),
		125 * 0.9942270686337396
	);
	const fromGrid = playbackBpm({
		beats: regularGrid(124.72, 8),
		positionSec: 1,
		tempoRatio: 0.9942270686337396,
		tagBpm: 125
	});
	assert.ok(Math.abs(fromGrid - 124.72 * 0.9942270686337396) < 1e-9);
});

test('isTempoLockedToMaster accepts exact 1x, 0.5x, and 2x within tolerance', () => {
	assert.equal(isTempoLockedToMaster(124, 124), true);
	assert.equal(isTempoLockedToMaster(124.04, 124), true, 'within default tolerance');
	assert.equal(isTempoLockedToMaster(62, 124), true, 'half-time follower');
	assert.equal(isTempoLockedToMaster(248, 124), true, 'double-time follower');
});

test('isTempoLockedToMaster rejects a candidate that matches no ratio', () => {
	assert.equal(isTempoLockedToMaster(130, 124), false);
	assert.equal(isTempoLockedToMaster(124.5, 124), false, 'past default tolerance');
	assert.equal(isTempoLockedToMaster(90, 124), false, 'not a half/double multiple');
});

test('isTempoLockedToMaster honours a caller-supplied tolerance', () => {
	assert.equal(isTempoLockedToMaster(124.3, 124, 0.5), true);
	assert.equal(isTempoLockedToMaster(124.3, 124, 0.1), false);
});

test('isTempoLockedToMaster has no mismatch to show without a valid reference', () => {
	assert.equal(isTempoLockedToMaster(null, 124), true, 'no live BPM yet');
	assert.equal(isTempoLockedToMaster(124, null), true, 'no elected master');
	assert.equal(isTempoLockedToMaster(null, null), true, 'neither deck ready');
	assert.equal(isTempoLockedToMaster(Number.NaN, 124), true, 'non-finite candidate');
	assert.equal(isTempoLockedToMaster(124, Number.NaN), true, 'non-finite master');
	assert.equal(isTempoLockedToMaster(0, 124), true, 'zero candidate');
	assert.equal(isTempoLockedToMaster(124, 0), true, 'zero master');
	assert.equal(isTempoLockedToMaster(-124, 124), true, 'negative candidate');
});

test('detectBeatgridIssue finds nothing on a regular, internally-consistent grid', () => {
	assert.equal(detectBeatgridIssue(regularGrid(124, 32)), null);
	assert.equal(detectBeatgridIssue(REAL_PQTZ_BEATS), null);
});

test('detectBeatgridIssue rejects missing or too-short grids without fabricating an issue', () => {
	assert.equal(detectBeatgridIssue(undefined), null);
	assert.equal(detectBeatgridIssue([]), null);
	assert.equal(detectBeatgridIssue([{ n: 1, bpm: 120, t: 0 }]), null);
});

test('planTempoRatioRamp lands exactly on the target ratio at the end of a fixed duration', () => {
	const steps = planTempoRatioRamp(1, 1.01);
	assert.ok(steps.length > 1, 'a real change ramps across more than one step');
	assert.equal(steps[0].offsetSec, 0, 'the first step applies at the sync instant');
	assert.equal(steps.at(-1).tempoRatio, 1.01, 'the final step lands exactly on target');
	assert.ok(
		steps.at(-1).offsetSec < REANCHOR_RAMP_DURATION_SEC,
		'every step stays within the bounded ramp window'
	);
});

test('planTempoRatioRamp moves monotonically toward the target with no overshoot', () => {
	const up = planTempoRatioRamp(1, 1.02);
	for (let i = 1; i < up.length; i++) {
		assert.ok(up[i].tempoRatio >= up[i - 1].tempoRatio, 'increasing ratio never dips backward');
		assert.ok(up[i].tempoRatio <= 1.02 + 1e-12, 'never overshoots the target');
	}
	const down = planTempoRatioRamp(1, 0.98);
	for (let i = 1; i < down.length; i++) {
		assert.ok(down[i].tempoRatio <= down[i - 1].tempoRatio, 'decreasing ratio never rises backward');
		assert.ok(down[i].tempoRatio >= 0.98 - 1e-12, 'never undershoots the target');
	}
});

test('planTempoRatioRamp keeps every per-step nudge small relative to a noisy re-anchor', () => {
	// The grid-noise case this ramp protects against: a re-anchor picks a
	// followerTempoRatio a fraction of a BPM away from the previous one
	// (see beat-sync-real-grid-regression.test.mjs). Each step must move
	// only a small slice of that gap, never the whole jump at once.
	const from = 1;
	const to = 1 + 0.4 / 125; // ~0.4 BPM grid-noise-sized correction at 125 BPM
	const steps = planTempoRatioRamp(from, to);
	let previous = from;
	for (const step of steps) {
		assert.ok(
			Math.abs(step.tempoRatio - previous) <= Math.abs(to - from) / steps.length + 1e-9,
			'no single step may absorb more than one ramp slice of the total correction'
		);
		previous = step.tempoRatio;
	}
});

test('planTempoRatioRamp is a one-step no-op when nothing actually changed', () => {
	const steps = planTempoRatioRamp(1.05, 1.05);
	assert.deepEqual(steps, [{ offsetSec: 0, tempoRatio: 1.05 }]);
});

test('planTempoRatioRamp honours caller-supplied duration and step size', () => {
	const steps = planTempoRatioRamp(1, 1.1, 0.1, 0.05);
	assert.equal(steps.length, 2);
	assert.equal(steps[0].offsetSec, 0);
	assert.equal(steps[1].offsetSec, 0.05);
	assert.equal(steps.at(-1).tempoRatio, 1.1);
});

test('planTempoRatioRamp rejects a step size larger than the ramp duration', () => {
	assert.throws(() => planTempoRatioRamp(1, 1.1, 0.1, 0.2), RangeError);
});

test('planTempoRatioRamp rejects non-finite or non-positive ratios and durations', () => {
	assert.throws(() => planTempoRatioRamp(0, 1.1), RangeError);
	assert.throws(() => planTempoRatioRamp(1, -1), RangeError);
	assert.throws(() => planTempoRatioRamp(1, 1.1, 0), RangeError);
	assert.throws(() => planTempoRatioRamp(1, 1.1, 0.25, 0), RangeError);
	assert.throws(() => planTempoRatioRamp(Number.NaN, 1.1), RangeError);
});

test('the ramp constants stay within the conservative window this fix documents', () => {
	assert.ok(REANCHOR_RAMP_DURATION_SEC >= 0.15 && REANCHOR_RAMP_DURATION_SEC <= 0.4);
	assert.ok(REANCHOR_RAMP_STEP_SEC > 0 && REANCHOR_RAMP_STEP_SEC < REANCHOR_RAMP_DURATION_SEC);
});

test('detectBeatgridIssue flags a mild field/interval disagreement as a warning', () => {
	const beats = [
		{ n: 1, bpm: 120, t: 0 },
		{ n: 2, bpm: 123, t: 0.5 }, // interval implies 120 bpm, field says 123 -> +3
		{ n: 3, bpm: 120, t: 1 }
	];
	const issue = detectBeatgridIssue(beats);
	assert.ok(issue !== null);
	assert.equal(issue.severity, 'warning');
	assert.equal(issue.atSec, 0.5);
	assert.ok(issue.disagreementBpm > BEATGRID_ISSUE_WARN_BPM);
	assert.ok(issue.disagreementBpm <= BEATGRID_ISSUE_ERROR_BPM);
});

test('detectBeatgridIssue flags a severe field/interval disagreement as an error', () => {
	// A short isolated burst (4 beats, well within BEATGRID_ISSUE_MAX_RUN) -
	// interval implies 60 bpm throughout, field claims 150.
	const beats = lyingFieldGrid(60, 150, 4);
	const issue = detectBeatgridIssue(beats);
	assert.ok(issue !== null);
	assert.equal(issue.severity, 'error');
	assert.ok(issue.disagreementBpm > BEATGRID_ISSUE_ERROR_BPM);
});

test('detectBeatgridIssue reports the single worst disagreement, not the first', () => {
	const beats = [
		{ n: 1, bpm: 120, t: 0 },
		{ n: 2, bpm: 123, t: 0.5 }, // mild: +3 bpm
		{ n: 3, bpm: 150, t: 1 }, // severe: interval 60 bpm, field 150 -> +90 bpm
		{ n: 4, bpm: 60, t: 2 }
	];
	const issue = detectBeatgridIssue(beats);
	assert.ok(issue !== null);
	assert.equal(issue.atSec, 1);
	assert.equal(issue.severity, 'error');
});

test('detectBeatgridIssue flags an isolated 1-3 beat blip surrounded by agreeing neighbors', () => {
	const beats = regularGrid(120, 16);
	// A single beat's field lies about an otherwise perfectly regular grid -
	// its neighbors on both sides still agree with their own real intervals.
	beats[8] = { ...beats[8], bpm: 135 };
	const issue = detectBeatgridIssue(beats);
	assert.ok(issue !== null);
	assert.equal(issue.atSec, beats[8].t);
	assert.ok(issue.disagreementBpm > BEATGRID_ISSUE_ERROR_BPM);
});

test('detectBeatgridIssue does not flag a genuinely sustained tempo drift the same way as noise', () => {
	// Field stays flat at 120 while the true interval tempo ramps smoothly
	// from 120 to 140 across many beats - a real accelerando, not a data
	// artifact, so disagreement drifts the SAME direction for a long run
	// (far beyond BEATGRID_ISSUE_MAX_RUN) and must not be flagged.
	const beats = sustainedDriftGrid(120, 120, 140, 24);
	assert.equal(detectBeatgridIssue(beats), null);
});

test('detectBeatgridIssue still finds an isolated blip even alongside a long sustained drift', () => {
	// A genuine short noise blip must not be diluted or hidden just because
	// a longer real drift also exists elsewhere in the same grid.
	const clean = regularGrid(120, 12);
	clean[6] = { ...clean[6], bpm: 135 };
	const lastCleanT = clean[clean.length - 1].t;
	const drift = sustainedDriftGrid(120, 120, 140, 24).map((beat) => ({
		...beat,
		t: beat.t + lastCleanT + 60 / 120
	}));
	const issue = detectBeatgridIssue([...clean, ...drift]);
	assert.ok(issue !== null, 'the isolated blip must still be found');
	assert.equal(issue.atSec, clean[6].t);
});

test('detectBeatgridIssue treats a run at or under the max-run cutoff as still isolated', () => {
	const beats = regularGrid(120, 20);
	// BEATGRID_ISSUE_MAX_RUN consecutive beats drifting the same direction -
	// at the boundary, still short enough to count as one noisy cluster.
	for (let i = 5; i < 5 + BEATGRID_ISSUE_MAX_RUN; i++) {
		beats[i] = { ...beats[i], bpm: beats[i].bpm + 3 };
	}
	const issue = detectBeatgridIssue(beats);
	assert.ok(issue !== null);
});

// Sol's counterexample, verbatim: a 200 BPM master against a 100 BPM follower
// sitting at 0.3 s on master beat 2. The fold is forced (raw ratio 2.0 is
// outside +-16%; only the 0.5x normalization fits), and the follower's beats
// fall every 0.6 s, so the nearest folded phase point is 0.3 s.
//
// The old loop filtered on `beat.n === masterBeatNumber` BEFORE it knew the
// normalization, so folded candidates only ever saw one follower beat in four.
// With masterBeatNumber = 2 the only candidates were n=2 beats (t = 0.6, 3.0,
// ...) and the anchor landed at 0.9 s - a whole 100-BPM beat past where the
// deck actually is. The bar-number constraint is meaningless for a fold: the
// fold has already surrendered the bar count, which is exactly what its orange
// warning says.
//
// Regression line:
// - if folded BAR candidates are filtered by the master's beat number again
//   then this plan jumps a full follower beat and the assertion below fails
test('a folded BAR anchor searches every follower beat number, not just the master\'s', () => {
	const masterGrid = regularGrid(200, 200);
	const followerGrid = regularGrid(100, 200);
	// Master beat index 1 is n=2 at t=0.3 with zero phase, so masterBeatNumber
	// is 2 and three quarters of the follower grid used to be unreachable.
	const masterPositionAtSyncSec = 0.3;
	const plan = computeFollowerSyncPlan({
		masterGrid,
		followerGrid,
		masterPositionAtSyncSec,
		followerPositionSec: 0.3,
		currentContextTimeSec: 0.5,
		syncAtContextTimeSec: 1,
		masterTempoRatio: 1,
		minFollowerTempoRatio: 0.84,
		maxFollowerTempoRatio: 1.16,
		mode: 'bar'
	});
	assert.equal(plan.masterBeatNumber, 2, 'the fixture must really put the master on beat 2');
	assert.equal(plan.tempoNormalization, 0.5, '200 against 100 can only lock as a half-tempo fold');
	// The load-bearing assertion. 0.9 is what the same-number filter produced.
	assert.ok(
		Math.abs(plan.followerPositionSec - 0.3) < 1e-6,
		`a folded BAR lock must take the NEAREST phase point (0.3s), got ${plan.followerPositionSec}`
	);
	assert.ok(
		Math.abs(plan.followerPositionSec - 0.9) > 1e-6,
		'0.9s is the anchor the bar-number filter used to force - a full follower beat away'
	);
});

// The other half of the same rule: constraining EXACT anchors to the master's
// beat number is not relaxed by the above. On a pair that locks exactly, BAR
// still lands on the matching PQTZ beat number.
test('an exact BAR anchor still lands on the master beat number', () => {
	const masterGrid = regularGrid(128, 200);
	const followerGrid = regularGrid(128, 200);
	const plan = computeFollowerSyncPlan({
		masterGrid,
		followerGrid,
		masterPositionAtSyncSec: 60 / 128,
		followerPositionSec: 10,
		currentContextTimeSec: 0.5,
		syncAtContextTimeSec: 1,
		masterTempoRatio: 1,
		minFollowerTempoRatio: 0.84,
		maxFollowerTempoRatio: 1.16,
		mode: 'bar'
	});
	assert.equal(plan.tempoNormalization, 1, 'an identical pair must lock exactly, never fold');
	assert.equal(plan.masterBeatNumber, 2);
	assert.equal(
		followerGrid[plan.followerBeatIndex].n,
		plan.masterBeatNumber,
		'an exact BAR lock must sit on the master\'s own PQTZ beat number'
	);
});


test('an armed downbeat inside the scheduling horizon rolls to the next one', () => {
	// Codex P1, PR #6834: 10 ms before the 2.025 s downbeat, with a 30 ms
	// processor lead + safety margin, that downbeat can no longer be scheduled
	// on time. The engine anchors at the first schedulable moment (2.045 s on
	// the track), so the resolver rolls to the next downbeat.
	const beats = [
		...REAL_PQTZ_BEATS,
		{ n: 1, bpm: 127, t: 3.915 },
		{ n: 2, bpm: 127, t: 4.387 }
	];
	const resolver = (pos) => nextDownbeatAtOrAfter(beats, pos);
	const late = armAtContextTime(resolver, { contextTime: 10.03, positionSec: 2.045, tempoRatio: 1 });
	assert.equal(late.armAtPositionSec, 3.915, 'an unschedulable downbeat was kept');
	assert.ok(Math.abs(late.contextTime - (10.03 + 1.87)) < 1e-9);
	// Control: with the anchor still before the downbeat it is kept.
	assert.equal(armAtContextTime(resolver, { contextTime: 10.03, positionSec: 2.02, tempoRatio: 1 }).armAtPositionSec, 2.025);
	// Tempo scales the wait in context time.
	assert.ok(Math.abs(armAtContextTime(4, { contextTime: 1, positionSec: 2, tempoRatio: 2 }).contextTime - 2) < 1e-9);
	// A fixed point already behind the anchor is refused, never scheduled late.
	assert.throws(() => armAtContextTime(2, { contextTime: 1, positionSec: 2.045, tempoRatio: 1 }), /precedes current position/);
	assert.throws(() => armAtContextTime(3, { contextTime: 1, positionSec: 2, tempoRatio: 0 }), /tempoRatio 0 must be positive/);
});

test('a seek pending before the first schedulable moment arms on the post-seek timeline (anchor math)', () => {
	// Codex P1, PR #6834: the deck plays at 10 s, a jump to 100 s is pending,
	// and the first schedulable moment is on the post-seek segment. The arm
	// lands at the downbeat after 100 s on that segment, not ~90 s later as
	// subtracting the pre-seek playhead from it did.
	// 120 BPM, a downbeat every 2 s.
	const beats = Array.from({ length: 240 }, (_, i) => ({ n: (i % 4) + 1, bpm: 120, t: i * 0.5 }));
	const resolver = (pos) => nextDownbeatAtOrAfter(beats, pos);
	const forward = armAtContextTime(resolver, { contextTime: 50.03, positionSec: 100.01, tempoRatio: 1 });
	assert.equal(forward.armAtPositionSec, 102);
	assert.ok(Math.abs(forward.contextTime - 52.02) < 1e-9, `forward jump waited ${forward.contextTime - 50.03} s`);
	// Backward jump (to 8 s): the downbeat comes from the post-seek timeline
	// too, rather than being discarded by a max against the pre-seek playhead.
	const backward = armAtContextTime(resolver, { contextTime: 50.03, positionSec: 8.01, tempoRatio: 1 });
	assert.equal(backward.armAtPositionSec, 10);
	assert.ok(Math.abs(backward.contextTime - 52.02) < 1e-9);
});

test('an arm whose downbeat lies past a pending change lands on that change; one before it keeps its downbeat', () => {
	// Codex P1s, PR #6834: the engine lands every new schedule no later than its
	// latest pending change, and no timer may hold the deck's command scope to
	// wait one out. 120 BPM, a downbeat every 2 s.
	const beats = Array.from({ length: 240 }, (_, i) => ({ n: (i % 4) + 1, bpm: 120, t: i * 0.5 }));
	const resolver = (pos) => nextDownbeatAtOrAfter(beats, pos);
	const anchor = { contextTime: 50.03, positionSec: 10.01, tempoRatio: 1 }; // next downbeat 12 s, at 52.02
	const capped = planArm(resolver, anchor, 51);
	assert.equal(capped.cappedAtPending, true);
	assert.equal(capped.contextTime, 51, 'reported a landing the engine cannot schedule');
	assert.ok(Math.abs(capped.armAtPositionSec - 10.98) < 1e-9);
	// Control: a downbeat before the pending change keeps it and supersedes the change.
	const before = planArm(resolver, anchor, 53);
	assert.equal(before.cappedAtPending, false);
	assert.ok(Math.abs(before.contextTime - 52.02) < 1e-9);
	assert.equal(before.armAtPositionSec, 12);
	// Control: landing exactly on the boundary is not capped.
	assert.equal(planArm(resolver, anchor, 52.02).cappedAtPending, false);
	// No pending change, or one already before the anchor (on its segment): the downbeat.
	assert.ok(Math.abs(planArm(resolver, anchor, null).contextTime - 52.02) < 1e-9);
	assert.ok(Math.abs(planArm(resolver, anchor, 50.0).contextTime - 52.02) < 1e-9);

	// Wiring: the engine plans inside the serialized schedule, on the first
	// moment it can land, passes the latest pending boundary, returns the time
	// actually sent (hotcue-arm-serialized-floor.test.mjs drives it), and never
	// waits while holding the command (performance-ipc's scope comment).
	const engine = readFileSync(new URL('../../src/lib/rb/audio-engine.svelte.ts', import.meta.url), 'utf8');
	const body = engine.slice(engine.indexOf('async armHotCueTrigger('), engine.indexOf('clearQuantizedLaunch(deck: DeckId): void'));
	assert.match(body, /const armWhen = \(earliestContextTime: number\): number => \{/);
	assert.match(body, /return planArm\(armAt, anchor, /);
	assert.match(body, /_schedulePress\(deck, armWhen, landAt, /);
	assert.match(body, /positionSec: _projectPositionAt\(deck, earliestContextTime\),/);
	assert.match(body, /tempoRatio: _tempoAt\(deck, earliestContextTime\)/);
	assert.match(body, /rt\.pending\[rt\.pending\.length - 1\]\?\.startContextTime \?\? null/);
	assert.match(body, /landedContextTime = effectiveWhen;/);
	assert.match(body, /return landedContextTime;/);
	assert.doesNotMatch(body, /setTimeout|_waitFor|for \(;;\)|while \(/, 'the arm waits while holding the deck command scope');
	assert.doesNotMatch(body, /_ctx\.currentTime/, 'the arm still reads the playhead at currentTime');
});
