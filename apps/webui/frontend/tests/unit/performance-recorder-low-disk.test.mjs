// [if] the recorder status says fewer than ten recording minutes are left on
// disk [then] the REC tooltip warns with the minutes left
//
// Regression lines:
// - if the warning is missing then a DJ runs out of disk mid-set unwarned
// - if a status without the field changes the tip then today's REC tooltip
//   shifts before the server sends the estimate

import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let recorder;

before(async () => {
	recorder = await loadTypeScriptModule('src/lib/sets/performance-recorder.ts', {
		viteApiBase: 'https://sets-api.example.test'
	});
});

const STATUS = { active: true, owned: true, elapsed_s: 60, audio_bytes: 2_000_000, clip_events: 0 };

test('nine minutes of disk left ends the tip with the low disk warning', () => {
	const tip = recorder.recordingTip({ ...STATUS, disk_minutes_left: 9 });
	assert.ok(tip.endsWith('low disk: 9 min left'), tip);
});

test('ten minutes, null or no disk estimate keeps the tip main returns today', () => {
	const today = 'Recording 1:00, 2 MB';
	assert.equal(recorder.recordingTip(STATUS), today);
	assert.equal(recorder.recordingTip({ ...STATUS, disk_minutes_left: 10 }), today);
	assert.equal(recorder.recordingTip({ ...STATUS, disk_minutes_left: null }), today);
});

test('no elapsed time keeps the tip null whatever the disk estimate says', () => {
	assert.equal(recorder.recordingTip({ ...STATUS, elapsed_s: null, disk_minutes_left: 3 }), null);
});

// [if] the recorder reports free space [then] the /sets headline shows it, and
// under 1 GiB free or ten minutes left it turns into a warning naming the minutes (#10366)
const GiB = 1024 ** 3;

test('the /sets disk line reads "Disk: 48.2 GB free" when space is plentiful', () => {
	assert.deepEqual(
		recorder.recorderDiskLine({ ...STATUS, disk_free_bytes: 48.2e9, disk_minutes_left: 400 }),
		{
			text: 'Disk: 48.2 GB free',
			warning: false
		}
	);
});

test('0.9 GiB free or nine minutes left turns the disk line into a warning that names the minutes', () => {
	const lowFree = recorder.recorderDiskLine({
		...STATUS,
		disk_free_bytes: 0.9 * GiB,
		disk_minutes_left: 95
	});
	assert.deepEqual(lowFree, {
		text: 'Low disk: 966 MB free, 95 min of recording left',
		warning: true
	});
	const lowMinutes = recorder.recorderDiskLine({
		...STATUS,
		disk_free_bytes: 5e9,
		disk_minutes_left: 9.4
	});
	assert.deepEqual(lowMinutes, {
		text: 'Low disk: 5.0 GB free, 9 min of recording left',
		warning: true
	});
});

test('the disk line returns to normal when space recovers, and is absent without a reading', () => {
	assert.equal(
		recorder.recorderDiskLine({ ...STATUS, disk_free_bytes: 2 * GiB, disk_minutes_left: 30 })
			.warning,
		false
	);
	assert.equal(
		recorder.recorderDiskLine({ ...STATUS, disk_free_bytes: 0.9 * GiB, disk_minutes_left: null })
			.text,
		'Low disk: 966 MB free'
	);
	assert.equal(recorder.recorderDiskLine(STATUS), null);
	assert.equal(recorder.recorderDiskLine({ ...STATUS, disk_free_bytes: null }), null);
});
