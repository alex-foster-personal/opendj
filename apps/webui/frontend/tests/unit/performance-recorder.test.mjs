import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { after, afterEach, before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

const API_BASE = 'https://sets-api.example.test';
const ENGINE_STUB = fileURLToPath(new URL('./fixtures/master-mix-engine-stub.ts', import.meta.url));
const RUST_MODE_STUB = fileURLToPath(
	new URL('./fixtures/master-mix-rust-mode-stub.ts', import.meta.url)
);
const iconRail = readFileSync(new URL('../../src/lib/components/rb/browser/IconRail.svelte', import.meta.url), 'utf8');
const performanceRecorderRail = readFileSync(new URL('../../src/lib/components/rb/browser/PerformanceRecorderRail.svelte', import.meta.url), 'utf8');
const recordInputPicker =
	readFileSync(new URL('../../src/lib/components/rb/browser/RecordInputPicker.svelte', import.meta.url), 'utf8') +
	readFileSync(new URL('../../src/lib/components/rb/browser/RecordInputPickerView.svelte', import.meta.url), 'utf8');
const browserPanel = readFileSync(new URL('../../src/lib/components/rb/BrowserPanel.svelte', import.meta.url), 'utf8');
let recorder;
let choice;
let originalFetch;
let requests;
let rememberedBody = '{"remembered":null}';
let chrome;
let workletForStopCheck = null;
let stopSawFlush = false;
let nextStatus = {
	active: true,
	session_id: '2026-09-05T12-00-00',
	pid: 42,
	owned: true,
	recoverable: false,
	capture: 'recording',
	capture_source: 'master',
	capture_error: null
};
const originalAudioWorkletNode = globalThis.AudioWorkletNode;

class ChromePort {
	constructor() {
		this.onmessage = null;
		this.sent = [];
		this.listeners = [];
	}
	postMessage(message) {
		this.sent.push(message);
		if (message.flush) queueMicrotask(() => this.listeners.forEach((listener) => listener({ data: { flushed: true } })));
	}
	addEventListener(_type, listener) {
		this.listeners.push(listener);
	}
	start() {}
	emit(data) {
		this.onmessage?.({ data });
	}
}

function chromeGraph({ addModule = async () => {} } = {}) {
	const node = { connect: () => {}, disconnect: () => {} };
	const context = {
		state: 'running',
		sampleRate: 48000,
		destination: {},
		audioWorklet: { addModule },
		resume: async () => {},
		createGain: () => ({ gain: { value: 1 }, connect: (target) => target, disconnect: () => {} })
	};
	const worklets = [];
	globalThis.AudioWorkletNode = class {
		constructor() {
			this.port = new ChromePort();
			worklets.push(this);
		}
		connect(target) {
			return target;
		}
		disconnect() {}
	};
	return { context, node, worklets };
}

async function settleChrome() {
	for (let i = 0; i < 10; i += 1) await new Promise((resolve) => setTimeout(resolve, 0));
}

before(async () => {
	originalFetch = globalThis.fetch;
	requests = [];
	globalThis.fetch = async (input, init = {}) => {
		const request = new Request(input, init);
		const body = request.body === null ? null : await request.clone().text();
		requests.push({ url: request.url, method: request.method, body });
		if (request.url.endsWith('/api/sets/recorder/remembered-input')) {
			return new Response(rememberedBody, { status: 200, headers: { 'content-type': 'application/json' } });
		}
		if (request.url.includes('/master-pcm')) return new Response(null, { status: 204 });
		if (request.url.includes('/stop')) {
			stopSawFlush = workletForStopCheck?.port.sent.some((message) => message.flush) === true;
			return new Response(JSON.stringify({ ...nextStatus, active: false, session_id: null, capture: 'none' }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			});
		}
		return new Response(
			JSON.stringify(nextStatus),
			{ status: 201, headers: { 'content-type': 'application/json' } }
		);
	};
		recorder = await loadTypeScriptModule('src/lib/sets/performance-recorder.ts', { viteApiBase: API_BASE });
	choice = await loadTypeScriptModule('src/lib/sets/record-input-choice.ts', { viteApiBase: API_BASE });
	chrome = await loadTypeScriptModule('tests/unit/fixtures/performance-recorder-chrome-entry.ts', {
		viteApiBase: API_BASE,
		alias: {
			'$lib/rb/audio-engine.svelte': ENGINE_STUB,
			'$lib/audio-engine/rust-mode.svelte': RUST_MODE_STUB
		}
	});
});

after(() => {
	globalThis.fetch = originalFetch;
	if (originalAudioWorkletNode === undefined) delete globalThis.AudioWorkletNode;
	else globalThis.AudioWorkletNode = originalAudioWorkletNode;
});

afterEach(async () => {
	if (chrome !== undefined) await chrome.stopMasterMixCapture();
	workletForStopCheck = null;
});

test('performance REC starts the recorder on the picked input BY NAME with an explicit source', async () => {
	requests.length = 0;
	await choice.startPerformanceRecorder({ kind: 'device', name: 'BlackHole 2ch' }, 'loopback');
	await choice.startPerformanceRecorder({ kind: 'device', name: 'Scarlett 2i2' }, 'midi');

	assert.deepEqual(
		requests.map((r) => [r.url, r.method, JSON.parse(r.body)]),
		[
			[
				`${API_BASE}/api/sets/recorder/start`,
				'POST',
				{
					session_id: null,
					sources: ['djay_monitor', 'opendj_decks'],
					source: 'loopback',
					device_name: 'BlackHole 2ch'
				}
			],
			[
				`${API_BASE}/api/sets/recorder/start`,
				'POST',
				{
					session_id: null,
					sources: ['djay_monitor', 'opendj_decks'],
					source: 'external',
					device_name: 'Scarlett 2i2'
				}
			]
		]
	);
});

test('performance REC master-mix and tracklist-only starts name their source, never an input', async () => {
	requests.length = 0;
	await choice.startPerformanceRecorder({ kind: 'master' }, 'machine');
	await choice.startPerformanceRecorder({ kind: 'none' }, 'midi');

	assert.deepEqual(
		requests.map((r) => JSON.parse(r.body)),
		[
			{ session_id: null, sources: ['djay_monitor', 'opendj_decks'], source: 'master' },
			{ session_id: null, sources: ['djay_monitor', 'opendj_decks'], source: 'none' }
		]
	);
});

test('the picked source is read back from the daemon, not browser storage that forgets per port', async () => {
	requests.length = 0;
	rememberedBody = JSON.stringify({ remembered: null });
	assert.equal(await choice.getRememberedInput(), null);
	rememberedBody = JSON.stringify({ remembered: { kind: 'device', name: 'Loopback Audio' } });
	assert.deepEqual(await choice.getRememberedInput(), { kind: 'device', name: 'Loopback Audio' });
	rememberedBody = JSON.stringify({ remembered: { kind: 'none', name: null } });
	assert.deepEqual(await choice.getRememberedInput(), { kind: 'none' });
	rememberedBody = JSON.stringify({ remembered: { kind: 'master', name: null } });
	assert.deepEqual(await choice.getRememberedInput(), { kind: 'master' });
	assert.deepEqual(
		requests.map((r) => [r.method, r.url]),
		Array(4).fill(['GET', `${API_BASE}/api/sets/recorder/remembered-input`])
	);
	assert.equal('rememberInput' in choice, false);
});

const DEVICES = {
	devices: [
		{ index: 0, name: 'MacBook Pro Microphone', loopback: false },
		{ index: 1, name: 'Scarlett 2i2', loopback: false },
		{ index: 2, name: 'BlackHole 2ch', loopback: true }
	],
	default_name: 'BlackHole 2ch'
};

test('the toggle is MACHINE | LOOPBACK | MIDI and each view lists only its inputs', () => {
	assert.deepEqual(
		choice.RECORD_MODES.map((m) => [m.mode, m.label]),
		[
			['machine', 'MACHINE'],
			['loopback', 'LOOPBACK'],
			['midi', 'MIDI']
		]
	);
	assert.deepEqual(choice.devicesForMode(DEVICES, 'machine'), []);
	assert.deepEqual(choice.devicesForMode(DEVICES, 'loopback').map((d) => d.name), ['BlackHole 2ch']);
	assert.deepEqual(choice.devicesForMode(DEVICES, 'midi').map((d) => d.name), [
		'MacBook Pro Microphone',
		'Scarlett 2i2'
	]);
	assert.deepEqual(choice.devicesForMode(null, 'loopback'), []);
	assert.match(choice.INSTALL_LOOPBACK_URL, /^https:\/\//);
});

test('the picker opens on MACHINE by default, the remembered choice while it can be made, never a mic', () => {
	const mic = { kind: 'device', name: 'MacBook Pro Microphone' };
	const sel = choice.initialRecordSelection;
	// Default: the master mix, needing no driver (SET-12).
	assert.deepEqual(sel(null, DEVICES, true), { mode: 'machine', choice: { kind: 'master' } });
	assert.deepEqual(sel(null, null, true), { mode: 'machine', choice: { kind: 'master' } });
	assert.deepEqual(sel({ kind: 'master' }, DEVICES, true), { mode: 'machine', choice: { kind: 'master' } });
	// Remembered inputs open in their own view.
	assert.deepEqual(sel(mic, DEVICES, true), { mode: 'midi', choice: mic });
	assert.deepEqual(sel({ kind: 'device', name: 'BlackHole 2ch' }, DEVICES, true), {
		mode: 'loopback',
		choice: { kind: 'device', name: 'BlackHole 2ch' }
	});
	assert.deepEqual(sel({ kind: 'none' }, null, true), { mode: 'midi', choice: { kind: 'none' } });
	assert.deepEqual(sel({ kind: 'device', name: 'Unplugged' }, DEVICES, true), {
		mode: 'machine',
		choice: { kind: 'master' }
	});
	// Rust engine: no master tap, so the loopback default, and never a mic.
	assert.deepEqual(sel({ kind: 'master' }, DEVICES, false), {
		mode: 'loopback',
		choice: { kind: 'device', name: 'BlackHole 2ch' }
	});
	assert.deepEqual(sel(null, { devices: DEVICES.devices.slice(0, 2), default_name: null }, false), {
		mode: 'loopback',
		choice: null
	});
	assert.equal(choice.defaultChoiceForMode('midi', DEVICES, true), null);
	assert.equal(choice.defaultChoiceForMode('machine', DEVICES, false), null);
	assert.match(choice.masterMixUnavailableReason(true), /Rust engine/);
	assert.equal(choice.masterMixUnavailableReason(false), null);
});

test('the live performance rail opens the in-app input picker instead of window.prompt', () => {
	assert.doesNotMatch(iconRail, /recordings - future apps\/sets/);
	assert.match(iconRail, /action: 'record'/);
	assert.match(iconRail, /disabled=\{isInert \|\| \(isRecord && \(recordingBusy \|\| \(recording && !recordingStoppable\)\)\)\}/);
	assert.match(iconRail, /isRecord \? onrecord : isUsb \? onusb : isTagList \? ontaglist : isExplorer \? onexplorer : isSoundcloud \? onsoundcloud : undefined/);
	// Gig mounts the recording rail; Library mode passes recordable=false (no REC).
	assert.match(browserPanel, /<PerformanceRecorderRail \{source\} onspotify=\{selectSpotifySource\} oncollection=\{selectCollectionSource\} \{historyOpen\} onhistory=\{selectHistorySource\} tagListCount=\{tagList\.tagListCount\.value\} tagListOpen=\{tagList\.isTagListId\(pane\.playlist_id\)\} ontaglist=\{openTagListUi\} \{explorerOpen\} onexplorer=\{selectExplorerSource\} \{soundcloudOpen\} onsoundcloud=\{selectSoundcloudSource\} recordable=\{library === null\} \/>/);
	assert.doesNotMatch(performanceRecorderRail, /window\.prompt/);
	assert.match(performanceRecorderRail, /usePerformanceRecorderChrome/);
	assert.match(performanceRecorderRail, /chrome\.togglePerformanceRecording/);
	assert.match(recordInputPicker, /const status = await startPerformanceRecorder\(choice, mode\)/);
	assert.match(performanceRecorderRail, /onstarted=\{\(status\) => chrome\.onPickerStarted\(status\)\}/);
	assert.match(recordInputPicker, /getRememberedInput\(\)/);
	assert.doesNotMatch(recordInputPicker, /localStorage/);
	assert.match(recordInputPicker, /if \(remembered\.status === 'rejected'\) rememberError = reason\(remembered\.reason\)/);
	assert.match(recordInputPicker, /data-testid="record-input-remember-error"/);
	assert.match(performanceRecorderRail, /<chrome\.RecordInputPicker/);
	const chrome = readFileSync(new URL('../../src/lib/sets/performance-recorder-chrome.svelte.ts', import.meta.url), 'utf8');
	assert.match(chrome, /loadRecordInputPicker/);
	assert.match(chrome, /await stopMasterTap\(\);\s*setRecorder\(await stopPerformanceRecorder\(status\)\)/);
	assert.match(chrome, /desiredMasterSession\(status\)/);
	assert.match(chrome, /reconcileMasterMixCaptureOwnership\(id\)/);
	assert.doesNotMatch(chrome, /if \(!recorder\.owned\) \{\s*return;\s*\}/);
	// SET-12, found live: a status poll landing mid-stop attached a second tap.
	assert.match(chrome, /stopping\s*\|\|\s*id === null/s);
	assert.match(performanceRecorderRail, /onrecord=\{\(\) => void chrome\.togglePerformanceRecording\(\)\}/);
	assert.match(recordInputPicker, /listRecorderDevices\(\)/);
	assert.match(recordInputPicker, /Tracklist only \(no audio\)/);
	assert.match(recordInputPicker, /variant\?: 'modal' \| 'popover'/);
});

test('status ownership loss detaches the real page tap without a stop request or toast', async () => {
	const graph = chromeGraph();
	chrome.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const page = chrome.createPerformanceRecorderChrome(() => true);
	requests.length = 0;
	chrome.toasts.splice(0);
	const owned = {
		active: true,
		session_id: 'owned-session',
		pid: 1,
		owned: true,
		recoverable: false,
		capture: 'recording',
		capture_source: 'master',
		capture_error: null
	};
	page.onPickerStarted(owned);
	await settleChrome();
	assert.equal(graph.worklets.length, 1);
	const [worklet] = graph.worklets;
	worklet.port.emit({ pcm: new ArrayBuffer(400), frames: 100 });
	await settleChrome();
	assert.equal(requests.filter((request) => request.url.includes('/master-pcm')).length, 1);
	page.onPickerStarted({ ...owned, owned: false, capture_source: null });
	await settleChrome();
	assert.equal(worklet.port.onmessage, null, 'external ownership detaches the tap');
	assert.equal(worklet.port.sent.some((message) => message.flush), false, 'external ownership does not flush');
	assert.equal(
		requests.some((request) => request.url.endsWith('/api/sets/recorder/stop')),
		false,
		'external ownership never calls the recorder stop endpoint'
	);
	assert.equal(chrome.toasts.length, 0, 'ownership loss does not raise a toast');
	const pcmRequests = requests.filter((request) => request.url.includes('/master-pcm'));
	worklet.port.emit({ pcm: new ArrayBuffer(400), frames: 100 });
	await settleChrome();
	assert.equal(requests.filter((request) => request.url.includes('/master-pcm')).length, pcmRequests.length);
	await page.refreshRecorderStatus();
});

test('an initially external recorder status creates no page tap', async () => {
	const graph = chromeGraph();
	chrome.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	await chrome.ensureMasterMixCapture('unknown-to-chrome');
	const page = chrome.createPerformanceRecorderChrome(() => true);
	page.onPickerStarted({
		active: true,
		session_id: 'external-session',
		pid: 2,
		owned: false,
		recoverable: false,
		capture: 'unknown',
		capture_source: null,
		capture_error: null
	});
	await settleChrome();
	assert.equal(graph.worklets.length, 1);
	assert.equal(graph.worklets[0].port.onmessage, null, 'chrome reconciles a pre-existing module tap');
	assert.equal(
		requests.some((request) => request.url.endsWith('/api/sets/recorder/stop')),
		false,
		'external initial status never stops the recorder'
	);
});

test('an ended owned master session detaches without flushing the stale tap', async () => {
	const graph = chromeGraph();
	chrome.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const page = chrome.createPerformanceRecorderChrome(() => true);
	const owned = {
		active: true,
		session_id: 'ended-session',
		pid: 3,
		owned: true,
		recoverable: false,
		capture: 'recording',
		capture_source: 'master',
		capture_error: null
	};
	page.onPickerStarted(owned);
	await settleChrome();
	const [worklet] = graph.worklets;
	page.onPickerStarted({ ...owned, active: false, session_id: null, capture_source: null, capture: 'none' });
	await settleChrome();
	assert.equal(worklet.port.onmessage, null);
	assert.equal(worklet.port.sent.some((message) => message.flush), false);
});

test('master-source loss and ownership recovery reattach exactly one tap, including a changed session', async () => {
	const graph = chromeGraph();
	chrome.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const page = chrome.createPerformanceRecorderChrome(() => true);
	const owned = {
		active: true,
		session_id: 'recover-session',
		pid: 4,
		owned: true,
		recoverable: false,
		capture: 'recording',
		capture_source: 'master',
		capture_error: null
	};
	page.onPickerStarted(owned);
	await settleChrome();
	assert.equal(graph.worklets.length, 1);
	page.onPickerStarted({ ...owned, capture_source: 'external' });
	await settleChrome();
	assert.equal(graph.worklets[0].port.onmessage, null);
	page.onPickerStarted(owned);
	await settleChrome();
	assert.equal(graph.worklets.length, 2, 'same-session ownership recovery attaches again');
	page.onPickerStarted({ ...owned, session_id: 'new-session' });
	await settleChrome();
	assert.equal(graph.worklets[1].port.onmessage, null);
	page.onPickerStarted({ ...owned, session_id: 'new-session' });
	await settleChrome();
	assert.equal(graph.worklets.length, 3, 'changed-session ownership recovery attaches once');
});

test('a stale import cannot attach after the newest status makes ownership external', async () => {
	let releaseModule;
	const moduleGate = new Promise((resolve) => (releaseModule = resolve));
	const graph = chromeGraph({ addModule: () => moduleGate });
	chrome.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const page = chrome.createPerformanceRecorderChrome(() => true);
	const owned = {
		active: true,
		session_id: 'slow-session',
		pid: 5,
		owned: true,
		recoverable: false,
		capture: 'recording',
		capture_source: 'master',
		capture_error: null
	};
	page.onPickerStarted(owned);
	await settleChrome();
	page.onPickerStarted({ ...owned, owned: false, capture_source: null });
	await settleChrome();
	releaseModule();
	await settleChrome();
	assert.equal(graph.worklets.every((worklet) => worklet.port.onmessage === null), true);
});

test('both REC button status reads reconcile external ownership without starting or stopping it', async () => {
	const graph = chromeGraph();
	chrome.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const page = chrome.createPerformanceRecorderChrome(() => true);
	const previous = nextStatus;
	nextStatus = {
		active: true,
		session_id: 'button-external',
		pid: 6,
		owned: false,
		recoverable: false,
		capture: 'unknown',
		capture_source: null,
		capture_error: null
	};
	requests.length = 0;
	try {
		await page.togglePerformanceRecording();
		await page.openRecordPanel();
		assert.equal(graph.worklets.length, 0);
		assert.equal(requests.some((request) => request.url.includes('/stop')), false);
	} finally {
		nextStatus = previous;
	}
});

test('explicit REC stop flushes the live tap before the daemon stop request', async () => {
	const graph = chromeGraph();
	chrome.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const page = chrome.createPerformanceRecorderChrome(() => true);
	const owned = {
		active: true,
		session_id: 'button-owned',
		pid: 7,
		owned: true,
		recoverable: false,
		capture: 'recording',
		capture_source: 'master',
		capture_error: null
	};
	nextStatus = owned;
	page.onPickerStarted(owned);
	await settleChrome();
	workletForStopCheck = graph.worklets[0];
	stopSawFlush = false;
	requests.length = 0;
	await page.togglePerformanceRecording();
	assert.equal(stopSawFlush, true, 'the stop endpoint is reached after the worklet flush');
	assert.equal(requests.some((request) => request.url.includes('/stop')), true);
	workletForStopCheck = null;
});

test('REC lights only once audio is written, not while the macOS microphone prompt is up', () => {
	const base = { active: true, session_id: 's', pid: 1, owned: true, recoverable: false };
	const waiting = recorder.recordRailState({ ...base, capture: 'waiting_permission' });
	assert.equal(waiting.recording, false);
	assert.equal(waiting.waiting, true);
	assert.equal(waiting.poll, 1000);
	assert.match(waiting.tip, /Waiting for microphone permission/);
	assert.equal(recorder.recordRailState({ ...base, capture: 'starting' }).recording, false);
	const failed = recorder.recordRailState({ ...base, capture: 'failed' });
	assert.equal(failed.recording, false);
	assert.equal(failed.poll, null);
	assert.match(failed.tip, /Set recording failed/);
	assert.doesNotMatch(failed.tip, /stopped recording; click to stop/);
	const stopped = recorder.recordRailState({ ...base, capture: 'stopped' });
	assert.match(stopped.tip, /stopped recording; click to stop/);
	// Controls: audio being written, and a tracklist-only recording, light REC.
	for (const capture of ['recording', 'none']) {
		const state = recorder.recordRailState({ ...base, capture });
		assert.equal(state.recording, true);
		assert.equal(state.stoppable, true);
	}
	// Codex P1 (PR #5164): a capture that is recording is still watched, so an
	// input unplugged mid-set reaches 'failed' and unlights REC; one with no
	// capture of ours (tracklist only, another process) is not polled.
	assert.equal(recorder.recordRailState({ ...base, capture: 'recording' }).poll, 3000);
	assert.equal(recorder.recordRailState({ ...base, capture: 'none' }).poll, null);
	assert.equal(recorder.recordRailState({ ...base, active: false, capture: 'none' }).recording, false);
	// SET-12: idle REC still re-reads, so an agent-started master recording gets its tap.
	assert.equal(recorder.recordRailState({ ...base, active: false, capture: 'none' }).poll, recorder.IDLE_POLL_MS);
});

test('foreign-owned active recordings name the owner and are not stoppable (SETREC-20)', () => {
	const foreign = {
		active: true,
		session_id: '2026-01-01T00-00-00',
		pid: 42,
		owned: false,
		recoverable: false,
		capture: 'unknown'
	};
	const state = recorder.recordRailState(foreign);
	assert.equal(state.recording, true);
	assert.equal(state.stoppable, false);
	assert.equal(state.poll, null);
	assert.match(state.tip, /process 42/i);
	const recoverable = recorder.recordRailState({ ...foreign, recoverable: true });
	assert.equal(recoverable.stoppable, false);
	assert.match(recoverable.tip, /finalize on Sessions/i);
	const idle = recorder.recordRailState({ ...foreign, active: false, capture: 'none' });
	assert.equal(idle.recording, false);
	assert.equal(idle.stoppable, false);
	assert.equal(idle.poll, recorder.IDLE_POLL_MS);
	const owned = recorder.recordRailState({
		...foreign,
		owned: true,
		capture: 'recording'
	});
	assert.equal(owned.recording, true);
	assert.equal(owned.stoppable, true);
});

test('stopPerformanceRecorder refuses foreign and recoverable owners with distinct errors', async () => {
	const idle = { active: false, session_id: null, pid: null, owned: false, recoverable: false, capture: 'none' };
	await assert.rejects(() => recorder.stopPerformanceRecorder(idle), /no active recording to stop/);
	const live = {
		active: true,
		session_id: 's',
		pid: 7,
		owned: false,
		recoverable: false,
		capture: 'unknown'
	};
	await assert.rejects(() => recorder.stopPerformanceRecorder(live), /owned by process 7/);
	const stale = { ...live, recoverable: true };
	await assert.rejects(() => recorder.stopPerformanceRecorder(stale), /finalize on Sessions/i);
});

test('the rail lights REC from the capture state and polls while it is waiting', () => {
	const chrome = readFileSync(new URL('../../src/lib/sets/performance-recorder-chrome.svelte.ts', import.meta.url), 'utf8');
	assert.match(performanceRecorderRail, /recording=\{chrome\.rail\.recording\}/);
	assert.match(performanceRecorderRail, /recordingWaiting=\{chrome\.rail\.waiting\}/);
	assert.match(chrome, /const after = rail\.poll;\s*if \(after === null \|\| !recordable\(\)\) return;/);
	assert.match(chrome, /setTimeout\(\(\) => void refreshRecorderStatus\(\), after\)/);
	assert.match(performanceRecorderRail, /recordingStoppable=\{chrome\.rail\.stoppable\}/);
	assert.match(iconRail, /class:waiting=\{isRecord && recordingWaiting\}/);
});

test('a capture that fails says why when the engine said, on both REC surfaces', () => {
	const base = { active: true, session_id: 's', pid: 1, owned: true, recoverable: false };
	const why = 'microphone access for Open DJ is off; turn it on in System Settings';
	assert.match(recorder.captureFailureMessage({ ...base, capture: 'failed', capture_error: why }), /System Settings/);
	assert.match(recorder.captureFailureMessage({ ...base, capture: 'failed', capture_error: null }), /audio input stopped\. Press REC/);
	// Controls: no failure, no message.
	assert.equal(recorder.captureFailureMessage({ ...base, capture: 'recording', capture_error: null }), null);
	assert.equal(recorder.captureFailureMessage({ ...base, active: false, capture: 'none' }), null);
	const chrome = readFileSync(new URL('../../src/lib/sets/performance-recorder-chrome.svelte.ts', import.meta.url), 'utf8');
	assert.match(chrome, /captureFailureMessage\(recorder\)/);
});

test('the /sets panel reads the capture state, not just active, and polls it', () => {
	const base = { active: true, session_id: 's', pid: 1, owned: true, recoverable: false };
	assert.equal(recorder.recorderHeadline({ ...base, capture: 'waiting_permission' }), 'Waiting for microphone permission');
	assert.equal(recorder.recorderHeadline({ ...base, capture: 'starting' }), 'Starting the audio input');
	assert.equal(recorder.recorderHeadline({ ...base, capture: 'failed' }), 'Audio input failed');
	assert.equal(recorder.recorderHeadline({ ...base, capture: 'recording' }), 'Recording');
	assert.equal(recorder.recorderHeadline({ ...base, active: false, capture: 'none' }), 'Recorder ready');
	const page = readFileSync(new URL('../../src/routes/sets/+page.svelte', import.meta.url), 'utf8');
	assert.match(page, /class:live=\{recorder\.active && rail\.recording\}/);
	assert.match(page, /<strong>\{recorderHeadline\(recorder\)\}<\/strong>/);
	assert.match(page, /setTimeout\(\(\) => void refreshRecorder\(\), after\)/);
	assert.match(page, /captureFailureMessage\(recorder\)/);
});

test('if master capture stalls after accepting audio then REC tip keeps the stall reason after refresh', () => {
	// [if] master capture stalls after accepting audio [then] failure tip names stall [⛔️ if clean stop only]
	const base = { active: true, session_id: 'stall-s', pid: 1, owned: true, recoverable: false };
	const stall = 'no master-mix audio';
	const failed = recorder.recordRailState(
		{ ...base, capture: 'failed', capture_error: stall },
		null
	);
	assert.match(failed.tip, /no master-mix audio/);
	assert.doesNotMatch(failed.tip, /stopped recording; click to stop/);
	const retained = recorder.updateRetainedCaptureFailure(null, {
		...base,
		capture: 'failed',
		capture_error: stall
	});
	const afterRefresh = recorder.recordRailState(
		{ ...base, capture: 'stopped', capture_error: null },
		retained
	);
	assert.match(afterRefresh.tip, /no master-mix audio/);
});

test('if an input capture reports its terminal reason then REC tip keeps it without capture_error', () => {
	// [if] an input capture reports its terminal reason [then] tip shows engine line [⛔️ if generic stop]
	const base = { active: true, session_id: 'mic-s', pid: 1, owned: true, recoverable: false };
	const why = 'microphone access for Open DJ is off; turn it on in System Settings';
	assert.match(
		recorder.recordRailState({ ...base, capture: 'failed', capture_error: why }).tip,
		/System Settings/
	);
	const retained = { sessionId: 'mic-s', reason: why };
	const refreshed = recorder.recordRailState(
		{ ...base, capture: 'stopped', capture_error: null },
		retained
	);
	assert.match(refreshed.tip, /System Settings/);
});

test('if a failed recording retains an error then the current session rail shows that error', () => {
	// [if] a failed recording has a retained error [then] the current session shows that error, [else stop].
	const base = { active: true, session_id: 'fail-s', pid: 1, owned: true, recoverable: false };
	const why = 'no master-mix audio';
	const retained = recorder.updateRetainedCaptureFailure(null, {
		...base,
		capture: 'failed',
		capture_error: why
	});
	assert.deepEqual(retained, { sessionId: 'fail-s', reason: why });
	const stopped = recorder.recordRailState(
		{ ...base, capture: 'stopped', capture_error: null },
		retained
	);
	assert.match(stopped.tip, /no master-mix audio/);
	assert.doesNotMatch(stopped.tip, /stopped recording; click to stop/);
});

test('if a new session records successfully then REC tip has no prior failure text', () => {
	// [if] a new session begins recording successfully [then] normal recording state has no old failure text, [else stop].
	const base = { active: true, pid: 1, owned: true, recoverable: false, elapsed_s: 12, audio_bytes: 1_000_000 };
	const stale = { sessionId: 'prior-fail', reason: 'no master-mix audio' };
	const healthy = recorder.recordRailState(
		{ ...base, session_id: 'fresh-s', capture: 'recording', capture_error: null },
		stale
	);
	assert.equal(healthy.recording, true);
	assert.match(healthy.tip, /^Recording /);
	assert.doesNotMatch(healthy.tip ?? '', /master-mix|Set recording failed/);
	assert.equal(
		recorder.updateRetainedCaptureFailure(stale, {
			...base,
			session_id: 'fresh-s',
			capture: 'recording',
			capture_error: null
		}),
		null
	);
});

test('if the same session resumes recording after a transient failure then REC shows recording only', () => {
	// [if] the same session becomes recording after a transient update [then] only documented session behavior is retained, [else stop].
	const base = { active: true, session_id: 'transient-s', pid: 1, owned: true, recoverable: false, elapsed_s: 30 };
	const why = 'input device vanished';
	let retained = recorder.updateRetainedCaptureFailure(null, {
		...base,
		capture: 'failed',
		capture_error: why
	});
	retained = recorder.updateRetainedCaptureFailure(retained, {
		...base,
		capture: 'recording',
		capture_error: null,
		audio_bytes: 5_000_000
	});
	assert.deepEqual(retained, { sessionId: 'transient-s', reason: why });
	const rail = recorder.recordRailState(
		{ ...base, capture: 'recording', capture_error: null, audio_bytes: 5_000_000 },
		retained
	);
	assert.equal(rail.recording, true);
	assert.match(rail.tip, /^Recording /);
	assert.doesNotMatch(rail.tip ?? '', /vanished|Set recording failed/);
});

test('if a user stops a healthy recording then REC tip is idle and retention does not leak', () => {
	// [if] a user stops a healthy recording [then] idle rail [⛔️ if prior failure tip]
	const base = { active: true, session_id: 'clean-s', pid: 1, owned: true, recoverable: false };
	const idle = recorder.recordRailState({ ...base, active: false, capture: 'none' }, {
		sessionId: 'old-s',
		reason: 'no master-mix audio'
	});
	assert.equal(idle.tip, null);
	assert.equal(idle.recording, false);
	const staleRetention = { sessionId: 'old-s', reason: 'no master-mix audio' };
	const newSession = recorder.recordRailState(
		{ ...base, session_id: 'new-s', capture: 'stopped' },
		staleRetention
	);
	assert.match(newSession.tip, /stopped recording; click to stop/);
	assert.equal(
		recorder.updateRetainedCaptureFailure(staleRetention, { ...base, active: false, capture: 'none' }),
		null
	);
});

test('if the REC tooltip does not say "Recording 12:34, 1.2 GB, clipped 3 times" then broken (issue #10371)', () => {
	const base = { active: true, session_id: 's', pid: 1, owned: true, recoverable: false, capture: 'recording' };
	const tip = (extra) => recorder.recordRailState({ ...base, elapsed_s: 754, audio_bytes: 1_200_000_000, ...extra }).tip;
	assert.equal(tip({ clip_events: 3 }), 'Recording 12:34, 1.2 GB, clipped 3 times');
	assert.equal(tip({ clip_events: 1 }), 'Recording 12:34, 1.2 GB, clipped 1 time');
	assert.equal(tip({ clip_events: 0 }), 'Recording 12:34, 1.2 GB');
	assert.equal(tip({ audio_bytes: null, clip_events: null }), 'Recording 12:34');
	assert.equal(recorder.recordRailState({ ...base, elapsed_s: null }).tip, null);
	assert.equal(recorder.formatRecordingElapsed(3754), '1:02:34');
	assert.equal(recorder.formatRecordingBytes(45_600_000), '46 MB');
});

test('if the REC tooltip does not show the on-disk size beside the timer, or the size per hour misreads, then broken (SETREC quality)', () => {
	const base = { active: true, session_id: 's', pid: 1, owned: true, recoverable: false, capture: 'recording' };
	const status = { ...base, elapsed_s: 754, audio_bytes: 1_200_000_000, recorded_bytes: 45_600_000, clip_events: 0 };
	assert.equal(recorder.recordRailState(status).tip, 'Recording 12:34, 46 MB');
	assert.equal(recorder.formatBytesPerHour(691_200_000), '691 MB per hour');
	assert.equal(recorder.formatBytesPerHour(86_400_000), '86 MB per hour');
	assert.equal(recorder.formatBytesPerHour(1_382_400_000), '1.4 GB per hour');
	const settingsOverlay = readFileSync(new URL('../../src/lib/components/settings/SettingsOverlay.svelte', import.meta.url), 'utf8');
	assert.match(settingsOverlay, /def\.control\.kind === 'recording_quality'/);
});

/** Pin the failure reason in the REC control's accessible text, not only in the transient toast. */
test('if capture fails with a reason then the REC button title and aria-label both carry it (issue #13006)', () => {
	// [if] capture fails with a reason [then] REC accessible text names it [⛔️ if toast-only]
	// [if] capture stops without a reason [then] normal stopped guidance stays [⛔️ if failure copy]
	// [if] capture is recording [then] failure text is absent [⛔️ if stale failure copy]
	const recordTip = iconRail.match(/\{@const tip = isRecord\s*\?\s*\(recordingTip \?\?/);
	assert.ok(recordTip, 'IconRail REC tip must prefer recordingTip');
	assert.match(iconRail, /title=\{tip\}/);
	assert.match(iconRail, /aria-label=\{tip\}/);
	assert.match(performanceRecorderRail, /recordingTip=\{chrome\.rail\.tip\}/);
	const chromeSource = readFileSync(
		new URL('../../src/lib/sets/performance-recorder-chrome.svelte.ts', import.meta.url),
		'utf8'
	);
	assert.match(chromeSource, /recordRailState\(recorder, retainedFailure\)/);

	const base = { active: true, session_id: 'a11y-s', pid: 1, owned: true, recoverable: false };
	const why = 'no master-mix audio';
	const retained = { sessionId: 'a11y-s', reason: why };
	const failed = recorder.recordRailState({ ...base, capture: 'failed', capture_error: why }, null);
	assert.match(failed.tip, /Set recording failed: no master-mix audio/);

	const stopped = recorder.recordRailState({ ...base, capture: 'stopped', capture_error: null }, null);
	assert.match(stopped.tip, /stopped recording; click to stop and keep what was recorded/);
	assert.doesNotMatch(stopped.tip, /failed/);

	const recording = recorder.recordRailState(
		{ ...base, capture: 'recording', capture_error: null, elapsed_s: 5 },
		retained
	);
	assert.equal(recording.recording, true);
	assert.doesNotMatch(recording.tip ?? '', /failed|no master-mix audio/);
});
