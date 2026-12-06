/**
 * SETUP-14. What the wizard's last screen says about analysis after a FOLDER
 * import.
 *
 * the maintainer, Wed 16 Sep 2026, after run 2 on the test Mac: "doesn't know to use our
 * own beat grid analysis when not importing from rbx ... just making sure it
 * at least uses it when it HAS to would be great."
 *
 * A folder import is the only path with no rekordbox ANLZ to read, so it is
 * the path where own analysis is not a preference but the only source there
 * is. The screen shipped before this said the tracks have "no BPM, no key and
 * no beatgrid ... and none are guessed" and stopped there, which reads as a
 * dead end even when the engine is about to analyze every one of them.
 *
 * - if a queue with work pending reads as nothing-to-do then the screen tells
 *   the user their library is finished when it has not started -> broken.
 * - if a drain that FAILED reads as work in progress then a build that cannot
 *   analyze at all shows a progress line forever -> broken, and it is the
 *   exact state measured on the shipped build.
 * - if an empty queue reads as work in progress then a rekordbox import, or a
 *   second visit to this screen, shows a bar that never moves -> broken.
 * - if the counts come from the import record rather than the live queue then
 *   the number stops moving the moment the screen renders -> broken.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

// Bundled through esbuild like every other .ts import under tests/unit: the
// pinned CI node (22.14.0) has no type stripping, so a bare .ts import throws
// ERR_UNKNOWN_FILE_EXTENSION there and only passed on runners whose host node
// shadowed the pinned one.
const { analysisFollowup } = await loadTypeScriptModule('src/lib/setup/analysis-followup.ts');

function queue(overrides = {}) {
	return {
		unmapped: 100,
		pending: 100,
		analyzed: 0,
		unreachable: 0,
		signature: 'abc',
		items: [],
		job: {
			running: false,
			phase: 'idle',
			steps: [],
			current_step: null,
			step_done: 0,
			step_total: 0,
			steps_completed: [],
			started_at: null,
			finished_at: null,
			error: null,
			log_tail: [],
			recently_done_ids: []
		},
		auto: {
			enabled: true,
			interval_s: 60,
			attempts: 0,
			last_started_at: null,
			last_signature: null,
			last_outcome: null
		},
		...overrides
	};
}

test('a queue not read yet is unknown, never a verdict', () => {
	assert.equal(analysisFollowup(null).state, 'unknown');
});

test('tracks waiting to be analyzed report working, with live counts', () => {
	const f = analysisFollowup(queue());
	assert.equal(f.state, 'working');
	assert.equal(f.analyzed, 0);
	assert.equal(f.total, 100);
	assert.match(f.message, /BPM/);
	assert.match(f.message, /0 of 100/);
});

test('progress is read from the live queue, not frozen at the import', () => {
	const f = analysisFollowup(queue({ pending: 63, analyzed: 37 }));
	assert.equal(f.state, 'working');
	assert.equal(f.analyzed, 37);
	assert.equal(f.total, 100);
	assert.match(f.message, /37 of 100/);
});

test('an emptied queue that analyzed something reports done', () => {
	const ready = { total: 100, bpm: 100, key: 100, keyGivenUp: 0 };
	const f = analysisFollowup(queue({ pending: 0, analyzed: 100 }), ready);
	assert.equal(f.state, 'done');
	assert.equal(f.analyzed, 100);
	assert.match(f.message, /100/);
});

test('a failed drain reports failed and carries the engine error verbatim', () => {
	const f = analysisFollowup(
		queue({ job: { ...queue().job, phase: 'error', error: 'BackendNotAvailable: librosa' } })
	);
	assert.equal(f.state, 'failed');
	assert.match(f.message, /BackendNotAvailable: librosa/);
});

test('a failed drain stays failed even while tracks are still pending', () => {
	// The overshoot control: "pending > 0 means working" would swallow the one
	// state the user most needs to see, because a failed drain leaves every
	// track pending by definition.
	const f = analysisFollowup(
		queue({ pending: 100, job: { ...queue().job, phase: 'error', error: 'boom' } })
	);
	assert.equal(f.state, 'failed');
});

test('nothing unmapped reports not-needed, not done and not working', () => {
	const f = analysisFollowup(queue({ unmapped: 0, pending: 0, analyzed: 0 }));
	assert.equal(f.state, 'not-needed');
});

test('tracks with no reachable audio are named separately, never folded into done', () => {
	const f = analysisFollowup(queue({ pending: 0, analyzed: 90, unreachable: 10 }));
	assert.equal(f.state, 'done');
	assert.equal(f.unreachable, 10);
	assert.match(f.message, /10/);
});

test('shouldStartDrain is true exactly when there is work and no job running', () => {
	const { shouldStartDrain } = analysisFollowup(queue());
	assert.equal(shouldStartDrain, true);
});

test('shouldStartDrain is false while a drain is already running', () => {
	const f = analysisFollowup(queue({ job: { ...queue().job, running: true, phase: 'running' } }));
	assert.equal(f.shouldStartDrain, false);
	assert.equal(f.state, 'working');
});

test('shouldStartDrain is false after a drain failed, so the wizard cannot loop', () => {
	const f = analysisFollowup(queue({ job: { ...queue().job, phase: 'error', error: 'boom' } }));
	assert.equal(f.shouldStartDrain, false);
});

test('shouldStartDrain is false when there is nothing to drain', () => {
	assert.equal(analysisFollowup(queue({ unmapped: 0, pending: 0 })).shouldStartDrain, false);
	assert.equal(analysisFollowup(null).shouldStartDrain, false);
});

// ----- the done screen tells the truth about BPM and key (alpha.3, Sat 5 Dec 2026) -----
// On the 8 GB test Mac the done screen said "Open DJ worked out the BPM, key and
// beatgrid for 6 of these tracks itself" while the library's Key and BPM
// columns stayed empty for minutes: `analyzed` counts the fast analysis pass,
// and the own BPM and key lanes land later. The counts now come from the
// library rows themselves.
const { analysisReadiness } = await loadTypeScriptModule('src/lib/setup/analysis-followup.ts');

function row(over = {}) {
	return { has_rb_mapping: false, bpm: null, key: null, key_status: 'missing', ...over };
}

test('done never claims BPM and key the library does not show yet', () => {
	const rows = [
		row({ bpm: 124 }),
		row({ bpm: 90, key: '8A', key_status: 'ok' }),
		row(),
		row(),
		row(),
		row()
	];
	const ready = analysisReadiness(rows);
	assert.deepEqual(ready, { total: 6, bpm: 2, key: 1, keyGivenUp: 0 });
	const f = analysisFollowup(queue({ unmapped: 6, pending: 0, analyzed: 6 }), ready);
	assert.equal(f.state, 'done');
	assert.doesNotMatch(f.message, /worked out the BPM, key and beatgrid for 6/);
	assert.match(f.message, /BPM is ready for 2 of 6/);
	assert.match(f.message, /key for 1 of 6/);
	assert.match(f.message, /background/);
});

test('done says all ready only when every row has BPM and a settled key', () => {
	const rows = [
		row({ bpm: 124, key: '6A', key_status: 'ok' }),
		row({ bpm: 90, key: null, key_status: 'failed' })
	];
	const f = analysisFollowup(
		queue({ unmapped: 2, pending: 0, analyzed: 2 }),
		analysisReadiness(rows)
	);
	assert.match(f.message, /BPM for all 2 tracks/);
	assert.match(f.message, /1 had no clear key/);
	assert.doesNotMatch(f.message, /background/);
});

test('done before the library rows are read promises nothing it has not seen', () => {
	const f = analysisFollowup(queue({ unmapped: 6, pending: 0, analyzed: 6 }), null);
	assert.equal(f.state, 'done');
	assert.doesNotMatch(f.message, /worked out the BPM, key and beatgrid/);
	assert.match(f.message, /background/);
});

test('rekordbox-mapped rows are not counted: they have rekordbox analysis', () => {
	const ready = analysisReadiness([row({ has_rb_mapping: true, bpm: 128 }), row()]);
	assert.equal(ready.total, 1);
	assert.equal(ready.bpm, 0);
});
