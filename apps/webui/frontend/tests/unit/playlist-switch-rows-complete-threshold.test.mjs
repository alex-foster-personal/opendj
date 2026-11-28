import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import { THRESHOLDS_P50_MS } from '../e2e/support/playlist-switch-bench-stats.mjs';

const payload = JSON.parse(
	readFileSync(new URL('../fixtures/library-playlist-switch-bench.json', import.meta.url), 'utf8')
);

test('rows-complete p50 target is 300 ms in both shared thresholds and fixture', () => {
	assert.equal(THRESHOLDS_P50_MS.playlist_switch_rows_complete_ms, 300);
	assert.equal(payload.thresholds_p50_ms.playlist_switch_rows_complete_ms, 300);
	assert.equal(
		THRESHOLDS_P50_MS.playlist_switch_rows_complete_ms,
		payload.thresholds_p50_ms.playlist_switch_rows_complete_ms
	);
});

test('shared thresholds and fixture have identical metric keys', () => {
	assert.deepEqual(
		Object.keys(THRESHOLDS_P50_MS).sort(),
		Object.keys(payload.thresholds_p50_ms).sort()
	);
});

test('historical baseline has no invented rows-complete measurement', () => {
	assert.equal(Object.hasOwn(payload.baseline_pre_fix, 'playlist_switch_rows_complete_ms'), false);
});
