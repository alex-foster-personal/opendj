// requirement: MIXUX-15847d
// Issue #10098: the master attenuator, 0, -6 or -12 dB under the master volume and the ceiling.
// [if] the attenuator is 0, -6 or -12 dB [then] masterGainValue is master times ceiling times 1, 0.501 or 0.251, and any other value is refused naming the set
// [if] a full-scale deck plays at -12 dB attenuation [then] the commanded-silence rule still reads it live
import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let att, ipc, prefs, topology, mixerState, deckStates;
let uninstall;
const near = (a, b) => Math.abs(a - b) < 5e-4;

before(async () => {
	({ att, ipc, prefs, topology, mixerState, deckStates } = await loadTypeScriptModule(
		'tests/unit/fixtures/master-attenuator-entry.ts',
		{ viteApiBase: 'http://127.0.0.1:9' }
	));
	globalThis.window = {};
	uninstall = ipc.installPerformanceBrowserIpc();
});

after(() => {
	uninstall();
	delete globalThis.window;
});

test('masterGainValue is the single master gain law', () => {
	assert.equal(att.masterGainValue(1, 1, 0), 1);
	assert.ok(near(att.masterGainValue(1, 1, -6), 0.501));
	assert.ok(near(att.masterGainValue(1, 1, -12), 0.251));
	assert.ok(near(att.masterGainValue(0.5, 1, -6), 0.2506));
	assert.ok(near(att.masterGainValue(1, 0.5, -6), 0.2506), 'under the ceiling too');
	assert.throws(() => att.assertMasterAttenuatorDb(-3), /must be one of 0\|-6\|-12 dB; got -3/);
	assert.equal(att.masterAttenuatorNote(0), '');
	assert.match(att.masterAttenuatorNote(-12), /-12 dB/);
});

test('a -12 dB attenuated full-scale deck still reads live to the commanded-silence rule', () => {
	const channel = mixerState.channels[1];
	const saved = { ...channel, master: mixerState.master, playing: deckStates[1].playing };
	Object.assign(channel, { trim: 0.5, fader: 1, assign: 'thru', cue_enabled: false });
	mixerState.master = 1;
	deckStates[1].playing = true;
	try {
		const gain = att.masterGainValue(1, 1, -12);
		assert.ok(topology.masterBusPathGain(mixerState, 1, null, gain) > 0);
		assert.equal(topology.mixerHoldsLiveDecksSilent(mixerState, deckStates, null, gain), false);
	} finally {
		Object.assign(channel, {
			trim: saved.trim,
			fader: saved.fader,
			assign: saved.assign,
			cue_enabled: saved.cue_enabled
		});
		mixerState.master = saved.master;
		deckStates[1].playing = saved.playing;
	}
});

test('master_attenuator sets the setting, re-applies the live gain and shows in the mixer mirror', async () => {
	let applied = 0;
	att.registerMasterAttenuatorApplier(() => (applied += 1));
	await window.musicDjToolsPerformance.dispatch({ type: 'master_attenuator', db: -6 });
	assert.equal(prefs.uiPrefs.master_attenuator_db, -6);
	assert.equal(applied, 1);
	assert.equal(ipc.queryPerformanceState().mixer.master_attenuator_db, -6);
	await assert.rejects(
		window.musicDjToolsPerformance.dispatch({ type: 'master_attenuator', db: -3 }),
		/0\|-6\|-12/
	);
	assert.equal(prefs.uiPrefs.master_attenuator_db, -6, 'a refusal changes nothing');
	await window.musicDjToolsPerformance.dispatch({ type: 'master_attenuator', db: 0 });
	att.registerMasterAttenuatorApplier(null);
});
