// [RESCUE-03] Processor-error partial and all-failed rescue coverage (#15641).
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let restore;
let math;

// Synthesized unit fixtures; no library or audio files are read.
const GRID_MS = Array.from({ length: 128 }, (_, index) => index * (60_000 / 128));

function _deck(overrides = {}) {
	return {
		deck_id: 1,
		stable_id: 'track-a',
		source_path: null,
		position_ms: 10_000,
		playing: true,
		beat_stamp: {
			kind: 'beatgrid',
			beat_index: 20,
			beat_n: 1,
			phase: 0
		},
		pitch: 1,
		pitch_range: 10,
		master_tempo_enabled: true,
		key_sync_enabled: false,
		quantize_enabled: true,
		beat_sync_enabled: true,
		sync_mode: 'bar',
		is_master: false,
		cue_ms: null,
		loop: null,
		hot_cue_armed: null,
		stems: {
			vocal: { muted: false, solo: false, gain: 1 },
			instrumental: { muted: false, solo: false, gain: 1 },
			drums: { muted: false, solo: false, gain: 1 }
		},
		mixer_channel: {
			trim: 0.5,
			eq_high: 0.5,
			eq_mid: 0.5,
			eq_low: 0.5,
			filter: 0.5,
			fader: 1,
			assign: 'THRU',
			cue_enabled: false
		},
		...overrides
	};
}

function _snapshot(now) {
	const deck = _deck();
	return {
		schema: 1,
		captured_at_ms: now - 2_000,
		reason: 'transport',
		app_posture: 'gig',
		master_deck: null,
		playlist_id: null,
		decks: {
			1: { ...deck, deck_id: 1 },
			2: { ...deck, deck_id: 2, stable_id: 'track-b' },
			3: { ...deck, deck_id: 3, playing: false, stable_id: null },
			4: { ...deck, deck_id: 4, playing: false, stable_id: null }
		},
		mixer: {
			crossfader: 0.5,
			master: 0.5,
			headphones: {
				mix: 0,
				level: 1,
				output_mode: 'practice',
				selected_master_output_device_id: null,
				selected_output_device_id: null
			}
		}
	};
}

before(async () => {
	restore = await loadTypeScriptModule('src/lib/rb/performance-rescue-restore.svelte.ts');
	math = await loadTypeScriptModule('src/lib/rb/performance-rescue-math.ts');
});

async function _restoreAtCeiling(processorErrors) {
	const calls = [];
	const toasts = [];
	const ceilingCallbacks = [];
	const now = 1_000_000;
	const snapshot = _snapshot(now);
	const query = () => ({
		version: 1,
		decks: {
			1: {
				stable_id: 'track-a',
				duration_ms: 120_000,
				processor_error: processorErrors[1],
				beatgrid_ms: GRID_MS
			},
			2: {
				stable_id: 'track-b',
				duration_ms: 120_000,
				processor_error: processorErrors[2],
				beatgrid_ms: GRID_MS
			},
			3: {},
			4: {}
		}
	});
	const pending = restore.runRescuePlaybackRestore(snapshot, {
		now: () => now,
		dispatch: async (command) => {
			calls.push(command);
			return { version: 1 };
		},
		query,
		setTimeout: (fn, delayMs) => {
			assert.equal(delayMs, math.RESCUE_DECODE_CEILING_MS);
			ceilingCallbacks.push(fn);
			return 1;
		},
		clearTimeout: () => {},
		requestAnimationFrame: () => {},
		pushToast: (...args) => {
			toasts.push(args);
		}
	});
	assert.equal(ceilingCallbacks.length, 1);
	// Let any premature completion reach dispatch before checking the ceiling boundary.
	await Promise.resolve();
	assert.equal(calls.filter((command) => command.type === 'rescue_resume').length, 0);
	assert.equal(restore.rescueRestoreStatus.phase, 'restoring');
	ceilingCallbacks[0]();
	await pending;
	return { calls, toasts };
}

test('[RESCUE-03] processor-error deck fails by name while the decoded deck resumes', async () => {
	const { calls, toasts } = await _restoreAtCeiling({
		1: null,
		2: 'Track decoder processor failed'
	});
	const resumes = calls.filter((command) => command.type === 'rescue_resume');
	assert.equal(resumes.length, 1);
	assert.deepEqual(
		resumes[0].decks.map((entry) => entry.deck),
		[1]
	);
	assert.equal(restore.rescueRestoreStatus.per_deck[1], 'decoded');
	assert.equal(restore.rescueRestoreStatus.per_deck[2], 'failed');
	assert.equal(restore.rescueRestoreStatus.phase, 'done');
	assert.match(toasts.at(-1)?.[0], /deck 2: not decoded/);
});

test('[RESCUE-03] processor errors on both decks fail without resuming', async () => {
	const { calls, toasts } = await _restoreAtCeiling({
		1: 'Track decoder processor failed',
		2: 'Track decoder processor failed'
	});
	assert.equal(calls.filter((command) => command.type === 'rescue_resume').length, 0);
	assert.equal(restore.rescueRestoreStatus.per_deck[1], 'failed');
	assert.equal(restore.rescueRestoreStatus.per_deck[2], 'failed');
	assert.equal(restore.rescueRestoreStatus.phase, 'failed');
	assert.deepEqual(toasts.at(-1), ['Rescue restore: no decks decoded in time', 'error']);
});
