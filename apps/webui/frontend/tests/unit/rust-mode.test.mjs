/**
 * Rust engine mode (NAE-13): the performance page driving odj-audio.
 *
 * Regression lines:
 * - if the default choice is anything but Web Audio in a browser tab or Tauri
 *   then broken; inside the Electron shell it is Web Audio until the Rust
 *   engine has stem and cue parity, then Rust (#14905, Fri 13 Nov 2026); an
 *   explicit or stored choice outranks either
 * - if a choice made inside Electron is kept only in localStorage then broken:
 *   the engine's port, so the page's origin, changes each launch (Codex
 *   4236763903); the shell's saved choice must outrank it
 * - if the library's load-and-play intent is refused in Rust mode then broken:
 *   every double-click or "load and play" would silently load nothing
 * - if an unknown ?engine= value silently falls back then broken
 * - if a command is both forwarded to the engine and refused as Web Audio only
 *   then broken: the two sets must not overlap
 * - if a Web Audio only command returns quietly in Rust mode then broken: it
 *   must fail by name, never look applied
 * - if a state frame from before a load lands on the newly loaded deck then
 *   broken: the old track's playhead would paint onto the new one
 * - if frames after the load are held back then broken (the overshoot): the
 *   deck would never show the engine's playhead
 * - if knob positions do not follow an acknowledged command then broken
 * - if a hot-cue command is taken from the page or refused then broken: the
 *   page's own cue logic drives the engine through `rustHotCueDriver`
 * - if the engine's wave_gains do not reach the deck's waveform gains then
 *   broken (WAVE-EQ-5230); if a frame without them is accepted quietly then
 *   broken: a contract break would read as a flat waveform
 * - if a late decode failure heard while a load is in flight is dropped then
 *   broken: the load publishes a track the engine already unloaded; if one
 *   that ended the earlier load is applied to the new one then broken too
 * - if the engine's master level never reaches the page meter then broken:
 *   with no AudioContext the ui-mirror meter stays stale for a whole set
 *   (Electron acceptance on the Air, Tue 3 Nov 2026); if a frame with no
 *   level keeps an earlier reading or reads as silence then broken too
 * - if an unload reaches the engine carrying refuseIfMaster then broken: the
 *   page enforces it, odj-audio refuses the flag, and a replace load onto an
 *   occupied deck fails (Fri 13 Nov 2026)
 * - if master cue, mono split, master mono or the attenuator runs its Web Audio
 *   setter in Rust mode then broken: the UI would report a change the native
 *   output never makes (#16037); each must be refused by name
 */
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let m;
before(async () => {
	m = await loadTypeScriptModule('tests/unit/fixtures/rust-mode-entry.ts');
});

function frame(n, deck) {
	return {
		type: 'state',
		frame: n,
		sample_rate: 48000,
		engine_time_ns: 0,
		decks: [
			{
				deck: 1,
				loaded: true,
				playing: false,
				position_ms: 0,
				duration_ms: 60000,
				rate: 0,
				tempo: 1,
				cue_ms: null,
				loop: null,
				wave_gains: { low: 1, mid: 1, high: 1 },
				...deck
			}
		],
		mixer: { crossfader: 0.5, master_volume: 1 },
		master: { muted: false, rms: 0 }
	};
}

test('each state frame hands the engine master level to the page meter, stamped on arrival', () => {
	m.resetMasterSilenceWatch();
	const playing = { ...frame(200, { playing: true, rate: 1 }), master: { muted: false, rms: 0.21 } };
	const before = Date.now();
	m.mirrorEngineState(playing);
	const live = m.masterSilenceState();
	assert.equal(live.rms, 0.21, 'the reading is the engine level, untouched');
	assert.ok(live.at_ms !== null && live.at_ms >= before && live.at_ms <= Date.now(), `stamp ${live.at_ms}`);
	// Silence measured is still a measurement: rms 0 with a fresh stamp.
	m.mirrorEngineState(frame(201, {}));
	assert.equal(m.masterSilenceState().rms, 0);
	assert.ok(m.masterSilenceState().at_ms !== null);
});

test('a state frame with no master level clears the reading instead of keeping or zeroing it', () => {
	m.resetMasterSilenceWatch();
	m.mirrorEngineState({ ...frame(300, {}), master: { muted: false, rms: 0.3 } });
	assert.equal(m.masterSilenceState().rms, 0.3);
	for (const master of [{ muted: false }, { muted: false, rms: Number.NaN }, { muted: false, rms: -1 }]) {
		m.mirrorEngineState({ ...frame(301, {}), master });
		const state = m.masterSilenceState();
		assert.equal(state.rms, null, `no level in ${JSON.stringify(master)} is no reading`);
		assert.equal(state.at_ms, null, 'an unmeasured frame carries no measurement stamp');
	}
});

test('Web Audio stays the default; ?engine= chooses and outranks the stored choice', () => {
	assert.equal(m.readEngineChoice('', null), 'webaudio');
	assert.equal(m.readEngineChoice('?engine=rust', null), 'rust');
	assert.equal(m.readEngineChoice('', 'rust'), 'rust');
	assert.equal(m.readEngineChoice('?engine=webaudio', 'rust'), 'webaudio');
	assert.throws(() => m.readEngineChoice('?engine=native', null), /engine=native is not one of/);
	assert.throws(() => m.readEngineChoice('', 'bogus'), /engine=bogus is not one of/);
});

test('Rust is the default inside the Electron shell only, once it has stem and cue parity; a choice outranks it', () => {
	const electron = { opendjShell: { kind: 'electron', version: 1 } };
	// #14905: Web Audio until RUST_PARITY_REQUIRED is empty (rust-mode-default-choice.test.mjs).
	assert.equal(m.defaultEngineChoice(electron), 'webaudio');
	assert.equal(m.defaultEngineChoice(electron, new Set()), 'rust');
	assert.equal(m.defaultEngineChoice({}), 'webaudio');
	assert.equal(m.defaultEngineChoice({ __TAURI_INTERNALS__: {} }), 'webaudio');
	// A bridge that is not the Electron one is not Electron.
	assert.equal(m.defaultEngineChoice({ opendjShell: { kind: 'other' } }), 'webaudio');
	assert.equal(m.readEngineChoice('', null, 'rust'), 'rust');
	assert.equal(m.readEngineChoice('?engine=webaudio', null, 'rust'), 'webaudio');
	assert.equal(m.readEngineChoice('', 'webaudio', 'rust'), 'webaudio');
	assert.equal(m.readEngineChoice('', null, 'webaudio'), 'webaudio');
});

test('inside Electron the shell-saved choice outranks this origin\'s storage, and a new choice is saved to the shell', async () => {
	const store = new Map([[m.ENGINE_PREF_KEY, 'rust']]);
	const saved = [];
	const prior = { window: globalThis.window, shell: globalThis.opendjShell, choice: globalThis.OPENDJ_AUDIO_ENGINE_CHOICE };
	globalThis.window = {
		localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) }
	};
	globalThis.opendjShell = { kind: 'electron', version: 1, setAudioEngineChoice: async (c) => void saved.push(c) };
	try {
		// Nothing saved by the shell: this origin's storage still decides.
		delete globalThis.OPENDJ_AUDIO_ENGINE_CHOICE;
		assert.equal(m.storedEngineChoice(), 'rust');
		// The shell's saved choice is the one that survives a relaunch's new origin.
		globalThis.OPENDJ_AUDIO_ENGINE_CHOICE = 'webaudio';
		assert.equal(m.storedEngineChoice(), 'webaudio');
		m.setStoredEngineChoice('rust');
		assert.deepEqual(saved, ['rust']);
		// Published only once the shell acknowledges the save.
		assert.equal(globalThis.OPENDJ_AUDIO_ENGINE_CHOICE, 'webaudio');
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(globalThis.OPENDJ_AUDIO_ENGINE_CHOICE, 'rust');
		assert.equal(m.rustMode.saved, 'rust');
		assert.equal(m.storedEngineChoice(), 'rust');
		// A save the shell refuses (disk full) is reported, and the previous
		// choice stays the one this page and the next launch see (Codex 4430422537).
		const reported = [];
		const priorError = console.error;
		console.error = (...args) => void reported.push(args.map(String).join(' '));
		globalThis.opendjShell.setAudioEngineChoice = async () => {
			throw new Error('ENOSPC');
		};
		try {
			m.setStoredEngineChoice('webaudio');
			await new Promise((resolve) => setTimeout(resolve, 0));
		} finally {
			console.error = priorError;
		}
		assert.equal(globalThis.OPENDJ_AUDIO_ENGINE_CHOICE, 'rust');
		assert.equal(m.rustMode.saved, 'rust');
		assert.equal(m.storedEngineChoice(), 'rust');
		assert.equal(reported.length, 1);
		assert.match(reported[0], /Audio engine choice not saved.*ENOSPC/);
		// Outside Electron nothing is sent to a shell.
		delete globalThis.opendjShell;
		m.setStoredEngineChoice('webaudio');
		assert.deepEqual(saved, ['rust']);
		assert.equal(store.get(m.ENGINE_PREF_KEY), 'webaudio');
	} finally {
		globalThis.window = prior.window;
		if (prior.shell === undefined) delete globalThis.opendjShell;
		else globalThis.opendjShell = prior.shell;
		if (prior.choice === undefined) delete globalThis.OPENDJ_AUDIO_ENGINE_CHOICE;
		else globalThis.OPENDJ_AUDIO_ENGINE_CHOICE = prior.choice;
	}
});

test('no command is both forwarded and refused', () => {
	const both = [...m.ENGINE_COMMANDS].filter((t) => m.WEB_AUDIO_ONLY.has(t));
	assert.deepEqual(both, []);
	// Positive control: the sets are populated, so an empty overlap means something.
	assert.ok(m.ENGINE_COMMANDS.has('play'));
	assert.ok(m.WEB_AUDIO_ONLY.has('safety_loop_save'));
	// FXTRANS-01: echo out is Web Audio automation on the color graph.
	assert.ok(m.WEB_AUDIO_ONLY.has('echo_out'));
	// Hot cues are the page's own logic, driving the engine through its driver.
	for (const t of ['hot_cue_save', 'hot_cue_trigger']) {
		assert.equal(m.ENGINE_COMMANDS.has(t) || m.WEB_AUDIO_ONLY.has(t), false, t);
	}
});

test('page-level preference toggles are not refused in rust mode (Codex 4286901139)', () => {
	// Two-track AutoPlay, the perf view and the PAD toggle only write a ui pref
	// the page reads; none touches the Web Audio clock, buffers or devices.
	for (const t of ['auto_play_two_track', 'set_perf_view', 'show_pads']) {
		assert.equal(m.WEB_AUDIO_ONLY.has(t), false, t);
	}
	// Control: a command that does reach into Web Audio is still refused.
	assert.ok(m.WEB_AUDIO_ONLY.has('auto_play_next_arm'));
});

test('pairing capture is not refused in rust mode (#7146, pairings in the Electron shell)', () => {
	// Open, EQ-adjuster removal and Capture read the frozen snapshot, live tempo
	// and master, and write over the pairings HTTP routes; none touches the Web
	// Audio clock, buffers or devices. Refusing Capture alone left the Create
	// pairing sheet unable to save under the Rust engine.
	for (const t of ['pairing_snapshot_open', 'pairing_snapshot_remove_eq_adjuster', 'pairing_snapshot_save']) {
		assert.equal(m.WEB_AUDIO_ONLY.has(t), false, t);
		assert.equal(m.ENGINE_COMMANDS.has(t), false, t);
	}
});

test('off: every command stays with the page', async () => {
	assert.equal(await m.executeInRustEngine({ type: 'play', deck: 1, playing: true }), false);
});

test('on: a Web Audio only command fails by name', async () => {
	m.rustMode.enabled = true;
	try {
		await assert.rejects(
			m.executeInRustEngine({ type: 'safety_loop_save', deck: 1 }),
			/RUST_ENGINE_UNAVAILABLE: safety_loop_save .* see PARITY-TODO/
		);
		// Not the engine's either: still the page's own.
		assert.equal(await m.executeInRustEngine({ type: 'browser_search', query: 'x' }), false);
		assert.equal(await m.executeInRustEngine({ type: 'hot_cue_clear', deck: 1, slot: 'A' }), false);
	} finally {
		m.rustMode.enabled = false;
	}
});

test('on: REV (DECKUX-16907) is refused by name, never forwarded or ignored', async () => {
	assert.equal(m.WEB_AUDIO_ONLY.has('reverse'), true);
	assert.equal(m.ENGINE_COMMANDS.has('reverse'), false);
	m.rustMode.enabled = true;
	try {
		await assert.rejects(
			m.executeInRustEngine({ type: 'reverse', deck: 1, enabled: true }),
			/RUST_ENGINE_UNAVAILABLE: reverse .* see PARITY-TODO/
		);
	} finally {
		m.rustMode.enabled = false;
	}
});

test('mixer master stages are refused by name in Rust mode (#16037)', async () => {
	const types = ['master_cue', 'headphone_mono_split', 'master_mono', 'master_attenuator'];
	for (const t of types) {
		assert.equal(m.WEB_AUDIO_ONLY.has(t), true, t);
		assert.equal(m.ENGINE_COMMANDS.has(t), false, t);
	}
	m.rustMode.enabled = true;
	try {
		for (const t of types) {
			assert.equal(m.rustCommandUnsupported(t), true, t);
			await assert.rejects(m.executeInRustEngine({ type: t }), new RegExp(`RUST_ENGINE_UNAVAILABLE: ${t} `));
		}
	} finally {
		m.rustMode.enabled = false;
	}
	for (const t of types) assert.equal(m.rustCommandUnsupported(t), false, `${t} plays on Web Audio`);
});

test('on: the load-and-play intent stays the page\'s own, never refused', async () => {
	// The library sends load_play_intent before every load; refusing it threw
	// before the load was ever sent, so nothing loaded in Rust mode.
	assert.equal(m.WEB_AUDIO_ONLY.has('load_play_intent'), false);
	assert.equal(m.ENGINE_COMMANDS.has('load_play_intent'), false);
	m.rustMode.enabled = true;
	try {
		assert.equal(
			await m.executeInRustEngine({ type: 'load_play_intent', deck: 1, generation: 1, desired_play: true }),
			false
		);
		// Control: a real Web Audio only command still refuses in the same state.
		await assert.rejects(m.executeInRustEngine({ type: 'safety_loop_arm', deck: 1 }), /RUST_ENGINE_UNAVAILABLE/);
	} finally {
		m.rustMode.enabled = false;
	}
});

test('the load fence holds back frames up to the one seen when the load landed', () => {
	const st = m.deckStates[1];
	st.stable_id = 'new-track';
	st.position_ms = 0;
	st.playing = false;

	m.loadFences[1] = Infinity;
	m.mirrorEngineState(frame(10, { position_ms: 14813 }));
	assert.equal(st.position_ms, 0, 'in flight: nothing is mirrored');

	m.loadFences[1] = 11;
	m.mirrorEngineState(frame(11, { position_ms: 14813 }));
	assert.equal(st.position_ms, 0, 'the frame current at landing may predate the swap');

	st.cue_ms = 480;
	m.mirrorEngineState(frame(12, { position_ms: 250, cue_ms: 100 }));
	assert.equal(st.position_ms, 250, 'a newer frame is mirrored');
	assert.equal(st.cue_ms, 480, 'the memory cue stays the page one');
	assert.equal(st.duration_ms, 60000);

	m.mirrorEngineState(frame(13, { playing: true, rate: 1, position_ms: 300, tempo: 1.02 }));
	assert.equal(st.playing, true);
	assert.equal(st.pitch, 1.02);
	delete m.loadFences[1];
});

test('an empty deck is never written from the feed', () => {
	const st = m.deckStates[1];
	st.stable_id = null;
	st.position_ms = 0;
	st.playing = false;
	m.mirrorEngineState(frame(100, { position_ms: 9000, playing: true }));
	assert.equal(st.position_ms, 0);
	assert.equal(st.playing, false);
});

test('a late decode failure clears its deck and says why; an empty deck stays untouched', () => {
	const st = m.deckStates[2];
	st.stable_id = 'late';
	st.title = 'Late';
	st.processor_error = null;
	m.applyLoadFailed({
		type: 'load_failed',
		deck: 2,
		error: { code: 'decode', message: 'decode error in late.mp3: bad frame' }
	});
	assert.equal(st.stable_id, null, 'the page still shows a track the engine unloaded');
	assert.equal(st.title, null);
	assert.match(st.processor_error, /late\.mp3: bad frame/);

	// Control: a deck with nothing loaded is not given an error.
	const empty = m.deckStates[3];
	empty.stable_id = null;
	empty.processor_error = null;
	m.applyLoadFailed({ type: 'load_failed', deck: 3, error: { code: 'decode', message: 'x' } });
	assert.equal(empty.processor_error, null);
});

test('a late failure heard while a load is in flight is held until that load settles', () => {
	const st = m.deckStates[2];
	const fail = (path) => ({
		type: 'load_failed',
		deck: 2,
		path,
		error: { code: 'decode', message: `decode error in ${path}: bad frame` }
	});
	// The new load's own rest fails before the page has published it: the
	// failure is not dropped against the empty deck, it ends the load once
	// published.
	st.stable_id = null;
	st.processor_error = null;
	m.holdLoadFailures(2);
	m.applyLoadFailed(fail('/music/new.mp3'));
	assert.equal(st.processor_error, null, 'applied before the load it ends was shown');
	st.stable_id = 'new';
	m.releaseLoadFailures(2, '/music/new.mp3');
	assert.equal(st.stable_id, null, 'the published load outlived its failed rest');
	assert.match(st.processor_error, /new\.mp3: bad frame/);

	// Control: a failure that ended the earlier load on the deck is dropped,
	// never applied to the load that replaced it.
	st.stable_id = 'old';
	st.processor_error = null;
	m.holdLoadFailures(2);
	m.applyLoadFailed(fail('/music/old.mp3'));
	st.stable_id = 'new';
	m.releaseLoadFailures(2, '/music/new.mp3');
	assert.equal(st.stable_id, 'new', "an earlier load's failure cleared the new one");
	assert.equal(st.processor_error, null);

	// A load that never publishes leaves the earlier track shown: a failure
	// held meanwhile ends that one.
	st.stable_id = 'old';
	m.holdLoadFailures(2);
	m.applyLoadFailed(fail('/music/old.mp3'));
	m.releaseLoadFailures(2, null);
	assert.equal(st.stable_id, null, 'the earlier track stayed shown after the engine unloaded it');

	// Nothing stays held once a load settles.
	st.stable_id = 'next';
	st.processor_error = null;
	m.applyLoadFailed(fail('/music/next.mp3'));
	assert.equal(st.stable_id, null, 'a failure after the load settled was held');
});

test('knobs follow acknowledged commands; unload clears the deck', () => {
	m.applyAcknowledged({ type: 'crossfader', value: 0.2 });
	assert.equal(m.mixerState.crossfader, 0.2);
	m.applyAcknowledged({ type: 'eq', deck: 2, band: 'low', value: 0.1 });
	assert.equal(m.mixerState.channels[2].eq_low, 0.1);
	m.applyAcknowledged({ type: 'pitch_range', deck: 3, range: 10 });
	assert.equal(m.pitchRanges[3], 10);

	const st = m.deckStates[4];
	st.stable_id = 'x';
	st.title = 'T';
	st.position_ms = 5;
	m.applyAcknowledged({ type: 'unload', deck: 4 });
	assert.equal(st.stable_id, null);
	assert.equal(st.title, null);
	assert.equal(st.position_ms, 0);
});

test('restart to load engine only after this page has committed to a different engine', () => {
	const store = new Map();
	const prior = globalThis.window;
	globalThis.window = {
		localStorage: {
			getItem: (k) => (store.has(k) ? store.get(k) : null),
			setItem: (k, v) => store.set(k, String(v))
		},
		location: { search: '' }
	};
	const priorEnabled = m.rustMode.enabled;
	const priorSaved = m.rustMode.saved;
	const priorCommitted = m.rustMode.committed;
	try {
		m.rustMode.enabled = false;
		m.rustMode.saved = null;
		m.rustMode.committed = false;
		m.setStoredEngineChoice('rust');
		assert.equal(
			m.engineRestartNeeded(),
			false,
			'before the page commits, the next load picks the engine up straight away'
		);
		m.rustMode.committed = true;
		m.rustMode.enabled = false;
		m.rustMode.saved = 'webaudio';
		m.setStoredEngineChoice('rust');
		assert.equal(m.engineRestartNeeded(), true);
		m.setStoredEngineChoice('webaudio');
		assert.equal(m.engineRestartNeeded(), false, 'changing back to the live engine clears it');
	} finally {
		m.rustMode.enabled = priorEnabled;
		m.rustMode.saved = priorSaved;
		m.rustMode.committed = priorCommitted;
		globalThis.window = prior;
	}
});

test('restart to load engine is one command: the Settings button and the agent bridge run it alike', () => {
	// Sol P1, PR #6829: the restart was a click handler only, with no agent path.
	assert.deepEqual(m.engineRestartTarget('http://h/performance?engine=rust&x=1'), {
		kind: 'assign',
		href: 'http://h/performance?x=1'
	});
	assert.deepEqual(m.engineRestartTarget('http://h/performance?x=1'), { kind: 'reload' });
	const prior = globalThis.window;
	const priorState = { enabled: m.rustMode.enabled, saved: m.rustMode.saved, committed: m.rustMode.committed };
	const calls = [];
	const store = new Map();
	globalThis.window = {
		localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)) },
		location: {
			href: 'http://h/performance?engine=webaudio',
			search: '?engine=webaudio',
			assign: (href) => calls.push(['assign', href]),
			reload: () => calls.push(['reload'])
		}
	};
	try {
		m.rustMode.committed = true;
		m.rustMode.enabled = false;
		m.rustMode.saved = 'webaudio';
		m.setStoredEngineChoice('webaudio');
		assert.throws(() => m.restartToLoadEngine(), /already the one this page runs/, 'a restart with nothing to load must refuse');
		assert.deepEqual(calls, []);
		m.setStoredEngineChoice('rust');
		m.restartToLoadEngine();
		assert.deepEqual(calls, [['assign', 'http://h/performance']], 'the ?engine= override would outrank the save');
		const overlay = readFileSync(new URL('../../src/lib/components/settings/SettingsOverlay.svelte', import.meta.url), 'utf8');
		assert.match(overlay, /restartToLoadEngine\(\);/, 'the Settings button no longer runs the shared command');
		assert.doesNotMatch(overlay, /searchParams\.delete\('engine'\)/, 'the button keeps a private copy of the restart');
	} finally {
		Object.assign(m.rustMode, priorState);
		globalThis.window = prior;
	}
});

test('the engine bridge exists on every route, before the performance page commits an engine', async () => {
	// Sol P1s, PR #6829: first installed from initRustMode() (performance only),
	// then from rust-mode's own load, which arrives only with the deferred
	// Settings prefetch. Now a tiny eager module the root layout imports.
	const prior = globalThis.window;
	const calls = [];
	globalThis.window = {
		localStorage: { getItem: () => null, setItem: () => {} },
		location: { href: 'http://h/library', search: '', assign: (h) => calls.push(h), reload: () => calls.push('reload') }
	};
	try {
		const bridgeMod = await loadTypeScriptModule('src/lib/audio-engine/engine-bridge.ts');
		bridgeMod.installAudioEngineBridge();
		const bridge = globalThis.window.__mdtAudioEngine;
		assert.ok(bridge, 'window.__mdtAudioEngine is missing once the eager bridge module loads');
		assert.equal(await bridge.restartNeeded(), false, 'a page with no engine asked for a restart');
		// restartToLoadEngine() is the only source of this error, so the bridge runs the button's restart.
		await assert.rejects(
			() => bridge.restartToLoad(),
			/^Error: restartToLoadEngine: this page runs no engine/,
			'the agent bridge runs a different restart than the Settings button'
		);
		assert.deepEqual(calls, []);
		const layout = readFileSync(new URL('../../src/routes/+layout.svelte', import.meta.url), 'utf8');
		assert.match(
			layout,
			/void import\('\$lib\/audio-engine\/engine-bridge'\)/,
			'the root layout must install the bridge on live builds'
		);
	} finally {
		globalThis.window = prior;
	}
});

test('Settings > Audio engine chooses the next load, Web Audio by default', async () => {
	const apply = await loadTypeScriptModule('src/lib/settings/apply.ts');
	const catalog = await loadTypeScriptModule('src/lib/settings/catalog.ts');
	const store = new Map();
	const prior = globalThis.window;
	globalThis.window = {
		localStorage: {
			getItem: (k) => (store.has(k) ? store.get(k) : null),
			setItem: (k, v) => store.set(k, String(v))
		}
	};
	try {
		assert.ok(apply.ALLOWED_SETTING_KEYS.includes('audio_engine'));
		const def = catalog.SETTINGS_CATALOG.find((d) => d.id === 'audio_engine');
		assert.ok(def?.implemented, 'the row renders live');
		assert.deepEqual(
			def.control.options.map((o) => o.value),
			['webaudio', 'rust']
		);

		assert.equal(apply.readSettingValue('audio_engine'), 'webaudio');
		apply.applySettingChange('audio_engine', 'rust');
		assert.equal(store.get(m.ENGINE_PREF_KEY), 'rust');
		assert.equal(apply.readSettingValue('audio_engine'), 'rust');
		apply.applySettingChange('audio_engine', 'webaudio');
		assert.equal(apply.readSettingValue('audio_engine'), 'webaudio');

		assert.throws(() => apply.applySettingChange('audio_engine', 'native'), /webaudio\|rust/);
		assert.equal(store.get(m.ENGINE_PREF_KEY), 'webaudio', 'a refused value writes nothing');
		// A corrupted stored value is loud, never quietly Web Audio.
		store.set(m.ENGINE_PREF_KEY, 'bogus');
		assert.throws(() => apply.readSettingValue('audio_engine'), /engine=bogus/);
	} finally {
		globalThis.window = prior;
	}
});

test('the engine wave_gains land on the deck waveform gains, and a frame without them throws', () => {
	const st = m.deckStates[1];
	st.stable_id = 'eq-track';
	m.mirrorEngineState(frame(200, { wave_gains: { low: 0.05, mid: 0.97, high: 1 } }));
	assert.deepEqual({ ...m.waveEqGains[1] }, { low: 0.05, mid: 0.97, high: 1 });
	const same = m.waveEqGains[1];
	m.mirrorEngineState(frame(201, { wave_gains: { low: 0.05, mid: 0.97, high: 1 } }));
	assert.equal(m.waveEqGains[1], same, 'unchanged gains keep their identity, so painters skip the repaint');
	m.mirrorEngineState(frame(202, { wave_gains: { low: 1, mid: 1, high: 1 } }));
	assert.equal(m.waveEqGains[1].low, 1, 'control: a release back to flat is mirrored too');
	m.mirrorEngineState(frame(205, { loaded: true, wave_gains: { low: 0.05, mid: 1, high: 1 } }));
	assert.equal(m.waveEqGains[1].low, 0.05, 'control: a loaded deck s cut is mirrored');
	m.mirrorEngineState(frame(206, { loaded: false, wave_gains: { low: 0.05, mid: 1, high: 1 } }));
	assert.equal(m.waveEqGains[1], null, 'an engine-side unload drops the deck s gains');
	assert.throws(() => m.mirrorEngineState(frame(207, { loaded: false, wave_gains: undefined })), /wave_gains must be an object/, 'an unloaded deck s report is still validated');
	assert.throws(() => m.mirrorEngineState(frame(203, { wave_gains: undefined })), /wave_gains must be an object/);
	assert.throws(() => m.mirrorEngineState(frame(204, { wave_gains: { low: -1, mid: 1, high: 1 } })), /wave_gains.low/);
	st.stable_id = null;
});

test('waveform gains paint only on a Rust engine page, with the setting on, for a reporting deck', () => {
	m.setDeckWaveGains(2, m.parseWaveGains({ low: 0.05, mid: 1, high: 1 }));
	try {
		m.rustMode.enabled = true;
		assert.equal(m.paintBandGains(2, true).low, 0.05, 'control: Rust page, setting on, the gains arrive');
		assert.equal(m.paintBandGains(2, false), null, 'setting off');
		assert.equal(m.paintBandGains(3, true), null, 'an unreported deck paints unscaled');
		m.rustMode.enabled = false;
		assert.equal(m.paintBandGains(2, true), null, 'a Web Audio page never paints stored Rust gains');
	} finally {
		m.rustMode.enabled = false;
		m.clearWaveGains();
	}
});

test('WAVE-EQ-16447: a Web Audio page paints its own engine s gains, a Rust page only the Rust feed s, and the source is reported', () => {
	const webGains = Object.freeze({ low: 0.04, mid: 1, high: 1 });
	m.setDeckWaveGains(2, m.parseWaveGains({ low: 0.5, mid: 1, high: 1 }));
	try {
		m.rustMode.enabled = false;
		m.registerWebAudioWaveGainSource(null);
		assert.equal(m.waveEqSource(), 'none', 'control: with no Web Audio source registered, nothing is claimed');
		assert.equal(m.paintBandGains(2, true), null);
		m.registerWebAudioWaveGainSource((deck) => (deck === 2 ? webGains : null));
		assert.equal(m.waveEqSource(), 'webaudio');
		assert.equal(m.paintBandGains(2, true), webGains, 'the Web Audio engine s gains paint');
		assert.equal(m.paintBandGains(2, false), null, 'setting off');
		assert.equal(m.paintBandGains(3, true), null, 'a deck the engine cannot read paints unscaled');
		m.rustMode.enabled = true;
		assert.equal(m.waveEqSource(), 'rust');
		assert.equal(m.paintBandGains(2, true).low, 0.5, 'a Rust page paints the Rust feed, never the Web Audio nodes');
	} finally {
		m.rustMode.enabled = false;
		m.registerWebAudioWaveGainSource(null);
		m.clearWaveGains();
	}
});

test('a load or unload forgets only that deck s gains; a new connection forgets all', () => {
	m.setDeckWaveGains(1, m.parseWaveGains({ low: 0.05, mid: 1, high: 1 }));
	m.setDeckWaveGains(2, m.parseWaveGains({ low: 1, mid: 0.1, high: 1 }));
	m.clearRustDeck(m.deckStates[1]);
	assert.equal(m.waveEqGains[1], null, 'the swapped deck draws unscaled until the engine reports its new track');
	assert.equal(m.waveEqGains[2].mid, 0.1, 'control: the other deck keeps its gains');
	m.clearWaveGains();
	assert.deepEqual([1, 2, 3, 4].map((d) => m.waveEqGains[d]), [null, null, null, null]);
});

test('connecting to an engine forgets the previous engine s gains before mirroring its state', () => {
	// Source pin: connectRustEngine needs a live engine route and socket to run,
	// so the ordering is asserted on its text.
	const src = readFileSync(new URL('../../src/lib/audio-engine/rust-engine.ts', import.meta.url), 'utf8');
	const body = src.slice(src.indexOf('export async function connectRustEngine'), src.indexOf('export async function executeRustCommand'));
	const clear = body.indexOf('clearWaveGains();');
	assert.ok(clear > 0, 'connectRustEngine clears every deck s gains');
	assert.ok(clear < body.indexOf('c.onState(mirrorEngineState)'), 'before the new engine s state is mirrored');
});

test('an unload reaches the engine without refuseIfMaster, which the page has already enforced', async () => {
	// Fri 13 Nov 2026: a replace load onto an occupied deck sent
	// { type: 'unload', refuseIfMaster: true } and odj-audio refused it
	// (unload.refuseIfMaster: no sync master to protect yet).
	const sent = [];
	m.installRustEngineClientForTest({
		connected: true,
		notBuilt: new Set(),
		send: (cmd) => {
			sent.push(cmd);
			return Promise.resolve({ type: 'result', id: null, ok: true });
		},
		positionMs: () => null
	});
	m.rustMaster.deck = null;
	try {
		await m.executeRustCommand({ type: 'unload', deck: 3, refuseIfMaster: true });
		await m.executeRustCommand({ type: 'unload', deck: 4 });
	} finally {
		m.installRustEngineClientForTest(null);
	}
	const unloads = sent.filter((c) => c.type === 'unload');
	assert.deepEqual(unloads[0], { type: 'unload', deck: 3 }, 'the flag never crosses the wire');
	assert.deepEqual(unloads[1], { type: 'unload', deck: 4 }, 'control: a plain unload is unchanged');
	assert.equal(unloads.length, 2);
});

test('Settings refuses master mono and the attenuator in Rust mode and names why (#16037)', async () => {
	const { apply, rustMode } = await loadTypeScriptModule('tests/unit/fixtures/rust-settings-refusal-entry.ts');
	assert.equal(apply.settingUnavailable('master_mono'), null, 'Web Audio: no note');
	assert.equal(apply.settingUnavailable('master_attenuator_db'), null);
	rustMode.enabled = true;
	try {
		assert.match(apply.settingUnavailable('master_mono'), /Web Audio only in Rust engine preview/);
		assert.match(apply.settingUnavailable('master_attenuator_db'), /Web Audio only in Rust engine preview/);
		assert.throws(() => apply.applySettingChange('master_mono', true), /RUST_ENGINE_UNAVAILABLE/);
		assert.throws(() => apply.applySettingChange('master_attenuator_db', '-12'), /RUST_ENGINE_UNAVAILABLE/);
	} finally {
		rustMode.enabled = false;
	}
});
