// requirement: SYNCLOG-15787
/**
 * Rust Beat Sync re-enable honours the master's grid trust (PLAY-28 parity
 * with Web Audio): a follower pressed onto a master with an untrusted grid
 * does not join, the warning toast fires, and one skipped SYNC_RESNAP line
 * names the reason.
 *
 * [if] the Rust path re-enables a follower while the master's grid is untrusted [then] no join is requested, one warn toast and one skipped SYNC_RESNAP line, [else stop].
 * [if] the master's grid is trusted [then] the follower joins and one snapped line is emitted, [else stop].
 * [if] the engine sources are read [then] neither hard-codes masterGridTrusted: true, [else stop].
 */
import assert from 'node:assert/strict';
import { after, before, beforeEach, test } from 'node:test';

import { ENGINE_SOURCE_PATHS, readFrontendSource } from './engine-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

let m;
let sent;
let toasts;

before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/rust-mode-entry.ts');
});

beforeEach(() => {
	toasts = [];
	sent = [];
	m.link.toast = (message, kind) => toasts.push({ message, kind });
	m.installRustEngineClientForTest({
		connected: true,
		notBuilt: new Set(),
		send: (cmd) => {
			sent.push(cmd);
			return Promise.resolve({ type: 'result', id: null, ok: true });
		},
		positionMs: () => 1000
	});
	m.rustMode.enabled = true;
	m.rustMode.keyLock = false;
	m.uiPrefs.beat_sync_max = false;
	for (const d of [1, 2, 3, 4]) {
		Object.assign(m.deckStates[d], {
			stable_id: null,
			playing: false,
			audible: false,
			is_master: false,
			anlz: null,
			loop: null,
			cue_ms: null,
			position_ms: 0,
			pitch: 1,
			beat_sync_enabled: false,
			quantize_enabled: false,
			quantize_grid_beats: 1,
			sync_mode: 'beat',
			sync_error: null
		});
		m.pitchRanges[d] = 8;
	}
	m.resetPerfEventLog();
});

after(() => {
	m.installRustEngineClientForTest(null);
	m.rustMode.enabled = false;
});

function grid(bpm, count) {
	const spb = 60 / bpm;
	return Array.from({ length: count }, (_, i) => ({ n: (i % 4) + 1, bpm, t: 0.1 + i * spb }));
}

function loadPlaying(deck, bpm, extraGrid = {}) {
	const beats = grid(bpm, 400);
	Object.assign(m.deckStates[deck], {
		stable_id: `track-${deck}`,
		duration_ms: beats.at(-1).t * 1000,
		playing: true,
		position_ms: 1000,
		anlz: {
			beatgrid: { source: 'rekordbox', beats, beat_count: beats.length, status: 'ok', ...extraGrid }
		}
	});
}

function resnapLines() {
	return m
		.readPerfEvents()
		.filter((e) => e.kind === 'SYNC_RESNAP')
		.map((e) => e.message);
}

function setMaster(deck) {
	m.rustMaster.mode = 'locked';
	m.rustMaster.deck = deck;
}

test('an untrusted master grid: no join, one warn toast, one skipped SYNC_RESNAP line', async () => {
	loadPlaying(1, 124, { source: 'own', static_grid_untrusted: true });
	loadPlaying(2, 126);
	setMaster(1);

	await m.executeInRustEngine({ type: 'beat_sync', deck: 2, enabled: true });

	assert.deepEqual(
		sent.filter((c) => c.deck === 2),
		[],
		'if an untrusted master grid still joins the follower then the Rust engine snaps to a guessed grid'
	);
	const warns = toasts.filter((t) => t.kind === 'warn');
	assert.equal(warns.length, 1, JSON.stringify(toasts));
	assert.match(warns[0].message, /no trusted beat grid/);
	const lines = resnapLines();
	assert.equal(lines.length, 1, JSON.stringify(lines));
	assert.match(lines[0], /outcome=skipped/);
	assert.match(lines[0], /reason=master_grid_untrusted/);
	assert.match(lines[0], /engine=rust/);
});

test('a trusted master grid: the follower joins and one snapped line is emitted', async () => {
	loadPlaying(1, 124);
	loadPlaying(2, 126);
	setMaster(1);

	await m.executeInRustEngine({ type: 'beat_sync', deck: 2, enabled: true });

	assert.ok(
		sent.some((c) => c.deck === 2),
		'the follower was never sent a join command'
	);
	assert.deepEqual(
		toasts.filter((t) => t.kind === 'warn'),
		[]
	);
	const lines = resnapLines();
	assert.equal(lines.length, 1, JSON.stringify(lines));
	assert.match(lines[0], /outcome=snapped/);
	assert.match(lines[0], /engine=rust/);
});

test('neither engine source hard-codes masterGridTrusted: true', () => {
	for (const path of [...ENGINE_SOURCE_PATHS, 'lib/audio-engine/rust-transport.ts'].map(
		(p) => `src/${p}`
	)) {
		assert.doesNotMatch(readFrontendSource(path), /masterGridTrusted: true/, path);
	}
});
