/**
 * Issue #12959: terminal vs retryable analysis failure UI state.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let analysisSource;

before(async () => {
	analysisSource = await loadTypeScriptModule('src/lib/rb/analysis-source.svelte.ts', {
		viteApiBase: 'http://127.0.0.1:9/analysis-terminal-failure'
	});
});

function anlzWithBeatgrid(beatgrid) {
	const empty = { length: 0, low: [], mid: [], high: [] };
	return {
		stable_id: 'sid-terminal-failure',
		points: 38400,
		waveform: { kind: 'mono', preview: empty, detail: empty },
		beatgrid,
		cues: [],
		phrases: []
	};
}

test('[if] analysis returns a terminal unsupported-input result [then] next safe action is named, [else stop]', () => {
	const anlz = anlzWithBeatgrid({
		source: 'own',
		status: 'failed',
		reason: analysisSource.ANALYSIS_TERMINAL_UNSUPPORTED_INPUT,
		beat_count: 0,
		beats: []
	});
	const state = analysisSource.resolveAnalysisFailureDisplayState({ anlz });
	assert.equal(state.presentation, 'terminal');
	assert.ok(state.nextSafeAction?.length > 0, 'terminal failure must name the next safe action');
	assert.match(state.nextSafeAction, /rekordbox/i);
});

test('[if] analysis returns a retryable service failure [then] state is retryable not terminal, [else stop]', () => {
	const err = { name: 'ApiError', status: 503, message: 'service unavailable', code: 'HTTP_503' };
	assert.equal(analysisSource.isRetryableAnalysisServiceFailure(err), true);
	const state = analysisSource.resolveAnalysisFailureDisplayState({
		anlz: null,
		serviceError: err
	});
	assert.equal(state.presentation, 'retryable');
	assert.notEqual(state.presentation, 'terminal');
	assert.ok(state.nextSafeAction?.includes('again'));
});

test('[if] a previous successful analysis value exists before terminal failure [then] stale success is not current, [else stop]', () => {
	const anlz = anlzWithBeatgrid({
		source: 'own',
		status: 'failed',
		reason: analysisSource.ANALYSIS_TERMINAL_UNSUPPORTED_INPUT,
		beat_count: 2,
		beats: [
			{ n: 1, bpm: 128, t: 0.1 },
			{ n: 2, bpm: 128, t: 0.55 }
		]
	});
	const state = analysisSource.resolveAnalysisFailureDisplayState({
		anlz,
		hadPriorSuccessfulAnalysis: true
	});
	assert.equal(state.presentation, 'terminal');
	assert.equal(state.clearsStaleSuccess, true);
	assert.equal(
		analysisSource.analysisShowsCurrentSuccess({ anlz, hadPriorSuccessfulAnalysis: true }),
		false,
		'stale beat bytes on a terminal payload must not read as current success'
	);
});
