/**
 * DECKCTL-16903 (#9764): deck tempo ranges 6, 10, 16 and WIDE, cycled in that
 * order like the rekordbox TEMPO range button (mimicked, no review round).
 *
 * REQ: DECKCTL-16903
 * [if] the range button is pressed at 6, 10, 16 and WIDE [then] it steps to 10, 16, WIDE and 6
 * [if] a stored snapshot or preset holds the retired 8 [then] it loads as 10
 * [if] a tempo is outside the new range [then] it clamps to the range edge, sign kept
 * [if] a live pitch_range command carries 8 or 12 [then ⛔️] the IPC guard refuses it
 * [if] the P key cycles from WIDE at +50% [then] it still picks 6 (the engine clamps)
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

globalThis.location ??= { search: '' };

let constants;
let guards;
let session;
let preset;
let rescue;
let tempoKeys;

before(async () => {
	constants = await loadTypeScriptModule('src/lib/player/constants.ts');
	guards = await loadTypeScriptModule('src/lib/rb/performance-ipc-guards.ts');
	session = await loadTypeScriptModule('src/lib/rb/performance-session-snapshot.ts');
	preset = {
		...(await loadTypeScriptModule('src/lib/rb/performance-preset.ts')),
		...(await loadTypeScriptModule('src/lib/rb/performance-preset-runner.ts'))
	};
	rescue = await loadTypeScriptModule('src/lib/rb/rescue-snapshot.ts');
	tempoKeys = await loadTypeScriptModule('src/lib/rb/tempo-keys.ts');
});

test('the range set is 6, 10, 16, WIDE and the cycle wraps in that order', () => {
	assert.deepEqual([...constants.PITCH_RANGES], [6, 10, 16, 100]);
	const { nextPitchRangeInCycle } = constants;
	assert.equal(nextPitchRangeInCycle(6), 10);
	assert.equal(nextPitchRangeInCycle(10), 16);
	assert.equal(nextPitchRangeInCycle(16), 100);
	assert.equal(nextPitchRangeInCycle(100), 6);
	assert.throws(() => nextPitchRangeInCycle(8), /invalid range/);
});

test('a stored 8 migrates to 10; members pass through; anything else is null', () => {
	const { migrateStoredPitchRange } = constants;
	assert.equal(migrateStoredPitchRange(8), 10);
	for (const range of [6, 10, 16, 100]) assert.equal(migrateStoredPitchRange(range), range);
	for (const bad of [12, '8', null, undefined, 0]) assert.equal(migrateStoredPitchRange(bad), null);
});

test('clampRatioToPitchRange keeps a fitting tempo and clamps an outside one with its sign', () => {
	const { clampRatioToPitchRange } = constants;
	assert.ok(Math.abs(clampRatioToPitchRange(1.12, 6) - 1.06) < 1e-12);
	assert.ok(Math.abs(clampRatioToPitchRange(0.9, 6) - 0.94) < 1e-12);
	assert.equal(clampRatioToPitchRange(1.03, 6), 1.03);
	assert.equal(clampRatioToPitchRange(1.5, 100), 1.5);
});

test('the pitch_range IPC guard accepts 6, 10, 16, 100 and refuses a live 8 or 12', () => {
	for (const range of [6, 10, 16, 100]) {
		assert.deepEqual(guards._parseCommand({ type: 'pitch_range', deck: 2, range }), {
			type: 'pitch_range',
			deck: 2,
			range
		});
	}
	for (const range of [8, 12, '10']) {
		assert.throws(
			() => guards._parseCommand({ type: 'pitch_range', deck: 2, range }),
			/range must be 6, 10, 16, or 100/
		);
	}
});

function _sessionDeck(pitch_range) {
	return {
		stable_id: null,
		position_ms: 0,
		pitch: 1,
		pitch_range,
		quantize_enabled: true,
		beat_sync_enabled: false,
		master_tempo_enabled: true,
		key_sync_enabled: false
	};
}

function _sessionInput(pitch_range) {
	const channel = {
		trim: 0.5,
		eq_high: 0.5,
		eq_mid: 0.5,
		eq_low: 0.5,
		filter: 0.5,
		fader: 1,
		assign: 'THRU'
	};
	const stem = { muted: false, solo: false, gain: 0.5 };
	const stems = { vocal: stem, instrumental: stem, drums: stem };
	return {
		captured_at_ms: 1,
		playlist_id: null,
		master_deck: null,
		stems: { 1: stems, 2: stems, 3: stems, 4: stems },
		mixer: {
			crossfader: 0.5,
			master: 0.5,
			channels: { 1: channel, 2: channel, 3: channel, 4: channel }
		},
		decks: {
			1: _sessionDeck(pitch_range),
			2: _sessionDeck(16),
			3: _sessionDeck(16),
			4: _sessionDeck(16)
		}
	};
}

test('a session snapshot saved with pitch_range 8 loads as 10; 10 round-trips; 8 is never written', () => {
	const raw = session.serializePerformanceSession(_sessionInput(10));
	assert.equal(session.parsePerformanceSession(raw).decks[1].pitch_range, 10);
	const stored = JSON.parse(raw);
	stored.decks[1].pitch_range = 8;
	assert.equal(session.parsePerformanceSession(JSON.stringify(stored)).decks[1].pitch_range, 10);
	assert.throws(() => session.serializePerformanceSession(_sessionInput(8)), /pitch_range invalid/);
});

function _presetDeck(deck, pitch_range, tempo_ratio) {
	return {
		deck,
		stable_id: `test-track-${deck}`,
		position_ms: 1000 * deck,
		loop: { in_ms: 1000 * deck, out_ms: 1000 * deck + 4000, beats: 8 },
		pitch_range,
		tempo_ratio,
		quantize_enabled: true,
		beat_sync_enabled: true,
		master_tempo_enabled: true,
		sync_mode: 'bar'
	};
}

test('a preset saved with pitch_range 8 plans a pitch_range 10 command', () => {
	const channel = { trim: 0.5, high: 0.5, mid: 0.5, low: 0.5, filter: 0.5, fader: 1, assign: 'A' };
	const stored = {
		version: 1,
		id: 'retired-8-preset',
		master_deck: 1,
		mixer: {
			crossfader: 0.5,
			master: 0,
			channels: { 1: channel, 2: channel, 3: channel, 4: channel }
		},
		decks: [
			_presetDeck(1, 8, 1.07),
			_presetDeck(2, 16, 1),
			_presetDeck(3, 16, 1),
			_presetDeck(4, 16, 1)
		]
	};
	assert.equal(preset.migratePerformancePreset(stored).decks[0].pitch_range, 10);
	assert.equal(
		stored.decks[0].pitch_range,
		8,
		'migration copies, it never mutates the stored preset'
	);
	const commands = JSON.stringify(preset.buildPerformancePresetPlan(stored));
	assert.match(commands, /"type":"pitch_range","deck":1,"range":10/);
	assert.doesNotMatch(commands, /"range":8/);
	assert.throws(
		() => preset.validatePerformancePreset(stored),
		/pitch_range must be 6, 10, 16, or 100/
	);
});

test('a rescue snapshot saved with pitch_range 8 parses as 10', () => {
	const parsed = rescue.parseRescueSnapshot({
		schema: 1,
		captured_at_ms: 1,
		app_posture: 'gig',
		decks: { 1: { deck_id: 1, pitch_range: 8 }, 2: { deck_id: 2, pitch_range: 16 } }
	});
	assert.equal(parsed.decks[1].pitch_range, 10);
	assert.equal(parsed.decks[2].pitch_range, 16);
});

test('the P key cycles from WIDE at +50% to 6: the engine clamps instead of the key skipping', () => {
	const command = tempoKeys.tempoKeyCommand(
		{ kind: 'pitch-range-cycle' },
		{ deck: 1, loaded: true, pitch: 1.5, range: 100 }
	);
	assert.deepEqual(command, { type: 'pitch_range', deck: 1, range: 6 });
});
