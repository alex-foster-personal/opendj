/**
 * requirement: MIXUX-15649
 *
 * Fader Start (issue #9775): [if] a fader move from zero does not play a paused deck at its cue point, a move to zero does not cue a playing deck, any other move or deck state acts, or the per-channel switch is not default off and reachable from settings and the performance bus [then] fail, [else stop].
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const ipcSource = readFileSync(
	new URL('../../src/lib/rb/performance-ipc.svelte.ts', import.meta.url),
	'utf8'
);

let m;

before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/fader-start-entry.ts');
});

const base = {
	enabled: true,
	before: 0,
	after: 0.4,
	playing: false,
	loaded: true,
	positionMs: 12_000,
	cueMs: 12_000
};

test('fader up from zero plays a paused deck at its cue point', () => {
	assert.equal(m.faderStartAction(base), 'play');
	assert.equal(m.faderStartAction({ ...base, positionMs: 12_008 }), 'play', 'within 10 ms is cued');
	assert.equal(
		m.faderStartAction({ ...base, cueMs: null, positionMs: 0 }),
		'play',
		'no cue: track start'
	);
});

test('fader down to zero cues a playing deck', () => {
	assert.equal(m.faderStartAction({ ...base, before: 0.7, after: 0, playing: true }), 'cue');
});

test('moves that do not cross zero, an uncued or playing deck, or the switch off do nothing', () => {
	for (const input of [
		{ ...base, before: 0.2, after: 0.8 },
		{ ...base, before: 0.8, after: 0.2, playing: true },
		{ ...base, before: 0, after: 0 },
		{ ...base, positionMs: 30_000 },
		{ ...base, playing: true },
		{ ...base, before: 0.7, after: 0, playing: false },
		{ ...base, enabled: false },
		{ ...base, loaded: false },
		{ ...base, before: 0.7, after: 0, playing: true, enabled: false }
	]) {
		assert.equal(m.faderStartAction(input), null, JSON.stringify(input));
	}
});

test('agent parity: fader_start sets the channel, the query reads it back, default off', async () => {
	globalThis.window = {};
	const uninstall = m.installPerformanceBrowserIpc();
	try {
		const handle = globalThis.window.musicDjToolsPerformance;
		for (const deck of [1, 2, 3, 4]) assert.equal(handle.query().decks[deck].fader_start, false);
		assert.equal(
			m.performanceCommandQueueScopes({ type: 'fader_start', deck: 2, enabled: true }),
			null
		);
		const after = await handle.dispatch({ type: 'fader_start', deck: 2, enabled: true });
		assert.equal(after.decks[2].fader_start, true);
		assert.equal(after.decks[1].fader_start, false);
		await assert.rejects(() => handle.dispatch({ type: 'fader_start', deck: 2, enabled: 'yes' }));
		await assert.rejects(() => handle.dispatch({ type: 'fader_start', deck: 2 }));
		await handle.dispatch({ type: 'fader_start', deck: 2, enabled: false });
		assert.equal(m.faderStartEnabled(2), false);
	} finally {
		uninstall();
		delete globalThis.window;
	}
});

test('the settings row is a per-channel multi_bool that reads and writes the same store', () => {
	const row = m.SETTINGS_CATALOG.find((def) => def.id === 'fader_start');
	assert.equal(row.group, 'mixer');
	assert.deepEqual(
		row.control.keys.map((key) => key.id),
		['1', '2', '3', '4']
	);
	assert.equal(m.readSettingValue('fader_start.3'), false);
	m.applySettingChange('fader_start.3', true);
	assert.equal(m.faderStartEnabled(3), true);
	assert.equal(m.readSettingValue('fader_start.3'), true);
	m.applySettingChange('fader_start.3', false);
	assert.equal(m.faderStartEnabled(3), false);
});

test('the live fader branch runs Fader Start after the move; scheduled plan steps do not', () => {
	assert.match(
		ipcSource,
		/const faderBefore = mixerState\.channels\[command\.deck\]\.fader;\s*engine\.setFader\(command\.deck, command\.value, pressT0Ms\);\s*await _faderStart\(command\.deck, faderBefore, command\.value, pressT0Ms\);/
	);
	assert.match(
		ipcSource,
		/if \(action === 'play'\) await _execute\(\{ type: 'play', deck, playing: true \}, pressT0Ms\);/
	);
	assert.match(
		ipcSource,
		/else if \(action === 'cue'\) await _execute\(\{ type: 'cue', deck \}, pressT0Ms\);/
	);
});
