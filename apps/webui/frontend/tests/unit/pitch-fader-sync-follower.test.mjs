/**
 * FT sync-pitch-toast: moving the pitch fader on a playing Beat Sync follower
 * is ignored the rekordbox way, with no red error toast.
 *
 * - if a playing follower's pitch fader move sends a tempo command (the engine refuses it and the UI toasts an error) then broken
 * - if a stopped follower, the master or an unsynced deck cannot move tempo with the fader then broken
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';
import { loadTypeScriptModule } from './load-typescript.mjs';

const IDS = [1, 2, 3, 4];
let lock;

before(async () => {
	lock = await loadTypeScriptModule('src/lib/rb/deck-tempo-lock.ts');
});

function grid(bpm = 128, count = 64) {
	const beats = [];
	for (let index = 0; index < count; index += 1)
		beats.push({ n: (index % 4) + 1, bpm, t: index * (60 / bpm) });
	return { beatgrid: { source: 'rekordbox', status: 'ok', beats, beat_count: beats.length } };
}

function deck({ playing = false, master = false, beatSync = false, anlz = grid() } = {}) {
	return { playing, is_master: master, beat_sync_enabled: beatSync, anlz };
}

function states(overrides) {
	const out = {};
	for (const id of IDS) out[id] = overrides[id] ?? deck({ anlz: null });
	return out;
}

test('a playing follower of a playing master ignores the pitch fader', () => {
	const s = states({
		1: deck({ playing: true, master: true }),
		2: deck({ playing: true, beatSync: true })
	});
	assert.equal(lock.pitchFaderSendsTempo(2, s, IDS), false);
	assert.match(lock.deckTempoLock(2, s, IDS), /CH2 follows CH1/);
});

test('stopped follower, master and unsynced deck still move tempo', () => {
	const stopped = states({ 1: deck({ playing: true, master: true }), 2: deck({ beatSync: true }) });
	assert.equal(lock.pitchFaderSendsTempo(2, stopped, IDS), true);
	const live = states({
		1: deck({ playing: true, master: true, beatSync: true }),
		2: deck({ playing: true })
	});
	assert.equal(lock.pitchFaderSendsTempo(1, live, IDS), true);
	assert.equal(lock.pitchFaderSendsTempo(2, live, IDS), true);
	const gridlessMaster = states({
		1: deck({ playing: true, master: true, anlz: null }),
		2: deck({ playing: true, beatSync: true })
	});
	assert.equal(lock.pitchFaderSendsTempo(2, gridlessMaster, IDS), true);
});
