// requirement: TRYER-14 TRYER-15
// tryer-model.ts createAuditioner: a new job never resumes or hears the previous job's audio.
// tryer-model.ts useBestTarget: Use best follows server job.best for mixed ineligible candidates.
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let model;

before(async () => {
	model = await loadTypeScriptModule('src/lib/tryer/tryer-model.ts');
});

// A rerender (TryerPanel render()) calls auditioner.reset() before the new job's first play. These pin that the
// reset leaves no old playhead or old media event able to touch the new job's audition.

class FakeAudio extends EventTarget {
	constructor(url, playResult) {
		super();
		this.url = url;
		this.currentTime = 0;
		this.paused = true;
		this.playResult = playResult;
	}
	play() {
		this.paused = false;
		return this.playResult();
	}
	pause() {
		this.paused = true;
	}
}

function auditionRig(playResult = () => Promise.resolve()) {
	const made = [];
	const ended = [];
	const failures = [];
	const auditioner = model.createAuditioner(
		(url) => {
			const audio = new FakeAudio(url, playResult);
			made.push(audio);
			return audio;
		},
		{ onEnded: () => ended.push('ended'), onFailure: (id, reason) => failures.push({ id, reason }) }
	);
	return { auditioner, made, ended, failures };
}

function candidate(id, score, vetoes = [], unknown = {}, opts = {}) {
	const refused = opts.refused ?? null;
	const rank_group =
		opts.rank_group ?? (refused ? 'refused' : unknown.alignment ? 'alignment unknown' : 'measured');
	return {
		id,
		plan: {},
		plan_sha256: `sha-${id}`,
		style: 'blend',
		bars: 16,
		metrics: {},
		factors: {},
		vetoes,
		measured: { k: 5, n: 7 },
		unknown,
		score: refused ? null : score,
		scorer_version: '0.1.0',
		render_ms: refused ? null : 10,
		score_ms: refused ? null : 2,
		refused,
		rank_group,
		render_url: `/api/v1/dj/try/j/candidates/${id}/audio`
	};
}

function jobShell(candidates, best, best_reason = '') {
	return {
		job_id: 'j',
		etag: '"try-j-r0"',
		out: 'o',
		in: 'i',
		n: candidates.length,
		context_bars: 4,
		scorer_version: '0.1.0',
		created_at: '2026-10-27T14:00:00+00:00',
		candidates,
		best,
		best_reason,
		pick: null
	};
}

test('[if] the top-looking card is refused or unknown [then] Use best is the server best M not R or U, [else stop].', () => {
	const R = candidate('R', null, [], {}, { refused: 'renderer timeout' });
	const U = candidate('U', 0.95, [], { alignment: 'too few beats' });
	const M = candidate('M', 0.4);
	const job = jobShell([R, U, M], 'M');
	assert.equal(model.useBestTarget(job), 'M', 'client must not promote refused R or unknown U');
	assert.equal(M.score < U.score, true, 'fixture: U would win a local sort but is ineligible');
	assert.equal(model.useBestTarget({ ...job, pick: { picked_candidate_id: 'M' } }), null);
});

test('[if] every candidate has unknown alignment [then] Use best is null like the server, [else stop].', () => {
	const job = jobShell(
		[
			candidate('U1', 0.8, [], { alignment: 'too few beats' }),
			candidate('U2', 0.9, [], { alignment: 'grid gap' })
		],
		null,
		'no measured scored unvetoed candidate'
	);
	assert.equal(model.useBestTarget(job), null);
});

test('[if] one measured unvetoed candidate exists [then] Use best is that server id, [else stop].', () => {
	const job = jobShell(
		[
			candidate('V', 0.99, [{ name: 'kick_flam_ms', value: 18, threshold: 10 }]),
			candidate('R', null, [], {}, { refused: 'no audio' }),
			candidate('E', 0.55)
		],
		'E'
	);
	assert.equal(model.useBestTarget(job), 'E');
});

test('[if] a new render starts while an old candidate is playing [then] the new job starts at 0 and old events are ignored, [else stop].', () => {
	const { auditioner, made, ended } = auditionRig();
	auditioner.play('c2', 'http://e/job1/c2.wav');
	made[0].currentTime = 42;
	assert.equal(auditioner.position('c2'), 42, 'control: the old candidate is mid-play');
	auditioner.reset();
	assert.equal(made[0].paused, true, 'the old render stops when the new one starts');
	assert.equal(auditioner.position('c2'), null, 'no playhead is drawn from the old job');
	made[0].dispatchEvent(new Event('ended'));
	assert.deepEqual(ended, [], "the old render's end does not stop the panel");
	auditioner.play('c2', 'http://e/job2/c2.wav');
	assert.equal(made.length, 2, 'the new job plays a fresh element');
	assert.equal(made[1].currentTime, 0, "the new job does not inherit the old candidate's playhead");
	made[1].dispatchEvent(new Event('ended'));
	assert.deepEqual(ended, ['ended'], "control: the current render's end is reported");
});

test('[if] an old audio element fails after a new candidate begins [then] no failure reaches the new job, [else stop].', async () => {
	const rejections = [];
	const { auditioner, made, failures } = auditionRig(
		() => new Promise((_resolve, reject) => rejections.push(reject))
	);
	auditioner.play('c1', 'http://e/job1/c1.wav');
	auditioner.reset();
	auditioner.play('c3', 'http://e/job2/c3.wav');
	made[0].dispatchEvent(new Event('error'));
	rejections[0](new Error('old render aborted'));
	await new Promise((resolve) => setImmediate(resolve));
	assert.deepEqual(failures, [], 'a late error or rejection from the old element changes nothing');
	made[1].dispatchEvent(new Event('error'));
	rejections[1](new Error('new render failed'));
	await new Promise((resolve) => setImmediate(resolve));
	assert.deepEqual(
		failures.map((failure) => failure.id),
		['c3', 'c3'],
		"control: the new candidate's own error and rejection are reported"
	);
});

test('[if] a new job reuses candidate id c1 [then] position and failures follow the new element only, [else stop].', () => {
	const { auditioner, made, failures } = auditionRig();
	auditioner.play('c1', 'http://e/job1/c1.wav');
	made[0].currentTime = 30;
	auditioner.reset();
	auditioner.play('c1', 'http://e/job2/c1.wav');
	assert.equal(made.length, 2, 'same id, new job: a fresh element');
	assert.equal(made[1].url, 'http://e/job2/c1.wav');
	assert.equal(auditioner.position('c1'), 0, "c1's playhead is the new render's, not job1's 30 s");
	made[0].currentTime = 55;
	assert.equal(auditioner.position('c1'), 0, "the old element's clock never drives the new c1");
	made[0].dispatchEvent(new Event('error'));
	assert.deepEqual(failures, [], "job1's c1 failing is not job2's c1 failing");
	made[1].dispatchEvent(new Event('error'));
	assert.deepEqual(
		failures.map((failure) => failure.id),
		['c1'],
		"control: the new c1's own error is reported"
	);
});

test('[if] Enter targets a focused Pick button [then] panel shortcuts yield, [else stop].', () => {
	const pickButton = { tagName: 'BUTTON', isContentEditable: false };
	assert.equal(model.shortcutsYieldTo(pickButton), true);
	assert.equal(model.resolveTryerAction('Enter', pickButton), null);
	assert.deepEqual(model.keyAction('Enter'), { kind: 'pick' });
});

test('[if] Space targets editable content [then] panel shortcuts yield, [else stop].', () => {
	const editable = { tagName: 'DIV', isContentEditable: true };
	assert.equal(model.shortcutsYieldTo(editable), true);
	assert.equal(model.resolveTryerAction(' ', editable), null);
});

test('[if] X is pressed with no focused control [then] swap is still routed, [else stop].', () => {
	assert.equal(model.shortcutsYieldTo(null), false);
	assert.deepEqual(model.resolveTryerAction('X', null), { kind: 'swap' });
	assert.deepEqual(model.resolveTryerAction('x', null), { kind: 'swap' });
});

test('[if] focus is on a control or editable element [then] all panel shortcuts yield, [else stop].', () => {
	for (const tag of ['BUTTON', 'A', 'INPUT', 'TEXTAREA', 'SELECT']) {
		assert.equal(model.shortcutsYieldTo({ tagName: tag, isContentEditable: false }), true, tag);
		for (const key of ['Enter', ' ', 'X'])
			assert.equal(
				model.resolveTryerAction(key, { tagName: tag, isContentEditable: false }),
				null,
				tag
			);
	}
	const editable = { tagName: 'DIV', isContentEditable: true };
	assert.equal(model.shortcutsYieldTo(editable), true, 'editable');
	for (const key of ['Enter', ' ', 'X'])
		assert.equal(model.resolveTryerAction(key, editable), null, key);
});

test('[if] focus is on inert content or absent [then] panel shortcuts resolve, [else stop].', () => {
	const inert = { tagName: 'DIV', isContentEditable: false };
	assert.equal(model.shortcutsYieldTo(inert), false, 'control: the page body keeps the shortcuts');
	assert.equal(model.shortcutsYieldTo(null), false);
	for (const target of [inert, null]) {
		assert.deepEqual(model.resolveTryerAction('Enter', target), { kind: 'pick' });
		assert.deepEqual(model.resolveTryerAction(' ', target), { kind: 'toggle' });
		assert.deepEqual(model.resolveTryerAction('X', target), { kind: 'swap' });
		assert.deepEqual(model.resolveTryerAction('x', target), { kind: 'swap' });
		assert.equal(model.resolveTryerAction('?', target), null);
	}
});
