/**
 * The fallback grid keeps the server's `backend` once it is merged into the
 * deck's payload, and one label function words it honestly (#15555, parent
 * #3950 acceptance 2).
 *
 * Regression lines:
 *  - if a builder drops `backend` then the deck cannot tell a librosa
 *    estimate from a measured grid
 *  - if the librosa label stops saying estimate, or names Beat This, then the
 *    worst-measured grid is presented as the native one
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;

function fallback(backend) {
	return {
		stable_id: 'sid-1',
		source: 'own',
		backend,
		backend_version: '0.10.2',
		bpm: 128,
		bpm_confidence: 0.5,
		anlz_available: false,
		beatgrid: {
			beat_count: 2,
			beats: [
				{ n: 1, t: 0.5, bpm: 128 },
				{ n: 2, t: 0.97, bpm: 128 }
			]
		}
	};
}

function emptyAnlz() {
	return {
		stable_id: 'sid-1',
		points: 0,
		waveform: {
			kind: 'mono',
			preview: { length: 0, low: [], mid: [], high: [] },
			detail: { length: 0, low: [], mid: [], high: [] }
		},
		beatgrid: { beat_count: 0, beats: [] },
		cues: [],
		phrases: [],
		vocals: { status: 'not_analyzed' },
		beatgrid_source: 'rekordbox',
		beatgrid_own_unavailable_reason: null
	};
}

before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/beatgrid-fallback.ts');
});

test('both builders keep the fallback backend on the merged grid', () => {
	assert.equal(mod.toSyntheticAnlzData(fallback('librosa')).beatgrid.fallback_backend, 'librosa');
	assert.equal(
		mod.withFallbackBeatgrid(emptyAnlz(), fallback('librosa')).beatgrid.fallback_backend,
		'librosa'
	);
});

test('the librosa label names librosa and says estimate, never Beat This', () => {
	const label = mod.fallbackGridLabel('librosa');
	assert.match(label, /librosa/);
	assert.match(label, /estimate/);
	assert.doesNotMatch(label, /Beat This/);
});

test('another backend is named without calling it an estimate', () => {
	const label = mod.fallbackGridLabel('own_beatgrid.backfill');
	assert.match(label, /own_beatgrid\.backfill/);
	assert.doesNotMatch(label, /estimate/);
});
