// requirement: MIXUX-16943
// Issue #10108: the TRIM range reached without the UI (typed command, the same bus the HTTP route and opendj use).
// [if] dispatching trim_range 9 does not set the setting, fire the engines' appliers and show in the mixer mirror [then] this test fails
// [if] trim_range 7 is accepted or changes anything [then] this test fails
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let law, ipc, prefs, graph, autoGain;
let uninstall;

before(async () => {
	({ law, ipc, prefs, graph, autoGain } = await loadTypeScriptModule(
		'tests/unit/fixtures/trim-range-entry.ts',
		{
			viteApiBase: 'http://127.0.0.1:9'
		}
	));
	globalThis.window = {};
	uninstall = ipc.installPerformanceBrowserIpc();
});

test('the real trim stage retains -6 dB auto gain when its range changes', () => {
	// Synthesized auto-gain dependency state; the trim stage runs its real code.
	const saved = autoGain.deckAutoGain[1];
	autoGain.deckAutoGain[1] = { state: 'ready', value: { effective_offset_db: -6 } };
	try {
		assert.equal(graph.trimStageGain(0.75, 1, 6), 1.5 * 10 ** (-6 / 20));
		assert.ok(Math.abs(graph.trimStageGain(1, 1, 9) - 10 ** (3 / 20)) < 1e-12);
	} finally {
		autoGain.deckAutoGain[1] = saved;
	}
});

after(() => {
	uninstall();
	delete globalThis.window;
});

test('trim_range sets the setting, re-applies every engine and shows in the mixer mirror', async () => {
	assert.equal(prefs.uiPrefs.trim_range_db, 6, 'the default is +6 dB');
	assert.equal(ipc.queryPerformanceState().mixer.trim_range_db, 6);
	let webAudio = 0;
	let rust = 0;
	const offWeb = law.registerTrimRangeApplier(() => (webAudio += 1));
	const offRust = law.registerTrimRangeApplier(() => (rust += 1));
	try {
		await window.musicDjToolsPerformance.dispatch({ type: 'trim_range', db: 9 });
		assert.equal(prefs.uiPrefs.trim_range_db, 9);
		assert.deepEqual([webAudio, rust], [1, 1], 'both registered engines re-apply');
		assert.equal(ipc.queryPerformanceState().mixer.trim_range_db, 9);
		await assert.rejects(
			window.musicDjToolsPerformance.dispatch({ type: 'trim_range', db: 7 }),
			/6\|9/
		);
		assert.equal(prefs.uiPrefs.trim_range_db, 9, 'a refusal changes nothing');
		assert.deepEqual([webAudio, rust], [1, 1], 'a refusal re-applies nothing');
		await window.musicDjToolsPerformance.dispatch({ type: 'trim_range', db: 6 });
		assert.equal(prefs.uiPrefs.trim_range_db, 6);
	} finally {
		offWeb();
		offRust();
	}
});
