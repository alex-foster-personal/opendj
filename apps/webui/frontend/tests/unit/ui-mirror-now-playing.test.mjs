import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

import { fixtureServerLaunch } from '../../scripts/fixture-server.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

const originalLocation = globalThis.location;
const originalLocalStorage = globalThis.localStorage;
const originalWindow = globalThis.window;

globalThis.location ??= { search: '' };

const storage = {
	getItem: () => null,
	setItem: () => {},
	removeItem: () => {},
	clear: () => {}
};
globalThis.localStorage = storage;
globalThis.window = { localStorage: storage };

let bundle;
let originalDecks;
let originalMixer;
let originalRoomSpeakers;

function withDocumentStub(run) {
	const prior = globalThis.document;
	globalThis.document = {
		querySelectorAll: () => [],
		visibilityState: 'visible',
		addEventListener: () => {},
		removeEventListener: () => {}
	};
	try {
		return run();
	} finally {
		if (prior === undefined) delete globalThis.document;
		else globalThis.document = prior;
	}
}

function buildMirror() {
	return withDocumentStub(() => bundle.buildUiMirror());
}

function setRoom({ known, on }) {
	bundle.roomSpeakers.known = known;
	bundle.roomSpeakers.on = on;
	bundle.roomSpeakers.error = null;
	bundle.roomSpeakers.topology = 'stereo';
}

function loadDeckOne() {
	// These are synthetic resolver inputs; this test does not claim real playback evidence.
	Object.assign(bundle.deckStates[1], {
		stable_id: 'synthetic-now-playing-track',
		artist: 'Synthetic Artist',
		title: 'Synthetic Title',
		bpm: 128,
		key: '8A',
		playing: true,
		audible: true
	});
}

function setChannel(deck, { fader, assign }) {
	Object.assign(bundle.mixerState.channels[deck], { fader, assign });
}

function freshDocument() {
	loadDeckOne();
	setRoom({ known: true, on: true });
	bundle.mixerState.crossfader = 0;
	setChannel(1, { fader: 1, assign: 'THRU' });
	return buildMirror();
}

function restoreStores() {
	if (!bundle || !originalDecks || !originalMixer || !originalRoomSpeakers) return;
	for (const deck of [1, 2, 3, 4]) Object.assign(bundle.deckStates[deck], originalDecks[deck]);
	for (const deck of [1, 2, 3, 4])
		Object.assign(bundle.mixerState.channels[deck], originalMixer.channels[deck]);
	Object.assign(bundle.mixerState, originalMixer, {
		channels: bundle.mixerState.channels,
		headphones: bundle.mixerState.headphones,
		booth: bundle.mixerState.booth,
		mic: bundle.mixerState.mic
	});
	for (const deck of [1, 2, 3, 4])
		Object.assign(bundle.mixerState.channels[deck], originalMixer.channels[deck]);
	Object.assign(bundle.roomSpeakers, originalRoomSpeakers);
	bundle.setCrossfaderCurveLaw('magic');
}

function restoreGlobal(name, value) {
	if (value === undefined) delete globalThis[name];
	else globalThis[name] = value;
}

function resolverProbe(observations) {
	const launch = fixtureServerLaunch({
		repoRoot: fileURLToPath(new URL('../../../../..', import.meta.url)),
		pythonTarget: fileURLToPath(
			new URL('./fixtures/now_playing_resolver_probe.py', import.meta.url)
		)
	});
	return new Promise((resolve, reject) => {
		const child = spawn(launch.command, launch.args, {
			cwd: launch.cwd,
			env: launch.env,
			stdio: ['pipe', 'pipe', 'pipe']
		});
		let stdout = '';
		let stderr = '';
		let timer;
		child.stdout.on('data', (chunk) => {
			stdout += String(chunk);
		});
		child.stderr.on('data', (chunk) => {
			stderr += String(chunk);
		});
		child.once('error', reject);
		child.once('close', (code, signal) => {
			clearTimeout(timer);
			if (code !== 0) {
				reject(new Error(`resolver probe exited ${code ?? 'null'} ${signal ?? ''}: ${stderr}`));
				return;
			}
			try {
				resolve(JSON.parse(stdout.trim()));
			} catch (error) {
				reject(new Error(`resolver probe returned invalid JSON: ${stdout}`, { cause: error }));
			}
		});
		timer = setTimeout(() => {
			child.kill();
			reject(new Error('resolver probe timed out after 10 seconds'));
		}, 10_000);
		child.stdin.end(JSON.stringify({ observations }) + '\n');
	});
}

test.before(async () => {
	bundle = await loadTypeScriptModule('tests/unit/fixtures/ui-mirror-browser-entry.ts', {
		viteApiBase: 'https://ui-mirror-now-playing.example.test'
	});
	bundle.installPerformanceBrowserIpc();
	originalDecks = structuredClone(bundle.deckStates);
	originalMixer = structuredClone(bundle.mixerState);
	originalRoomSpeakers = structuredClone(bundle.roomSpeakers);
});

test.afterEach(() => {
	restoreStores();
});

test.after(() => {
	restoreStores();
	restoreGlobal('location', originalLocation);
	restoreGlobal('localStorage', originalLocalStorage);
	restoreGlobal('window', originalWindow);
});

test('publishes the exact unknown, off and on speaker observations', () => {
	setRoom({ known: false, on: false });
	assert.equal(buildMirror().room_output, null);
	setRoom({ known: true, on: false });
	assert.deepEqual(buildMirror().room_output, {
		speakers_on: false,
		room_path: 'whole_output',
		poll_home: null
	});
	setRoom({ known: true, on: true });
	assert.deepEqual(buildMirror().room_output, {
		speakers_on: true,
		room_path: 'whole_output',
		poll_home: null
	});
});

test('projects all mixer channels without mutating the source snapshot', () => {
	const before = structuredClone(bundle.mixerState);
	bundle.mixerState.crossfader = 0.25;
	setChannel(1, { fader: 1, assign: 'A' });
	setChannel(2, { fader: 0.75, assign: 'B' });
	setChannel(3, { fader: 0.5, assign: 'THRU' });
	setChannel(4, { fader: 0, assign: 'A' });
	const sourceAfter = structuredClone(bundle.mixerState);
	const mirror = buildMirror();
	const channels = mirror.mixer.channels;
	assert.equal(Object.keys(channels).length, 4);
	assert.equal(channels[1].fader, 1);
	assert.equal(channels[2].eq_low, before.channels[2].eq_low);
	assert.equal(channels[3].assign, 'THRU');
	assert.equal(channels[4].on_air_gain, 0);
	assert.equal(channels[1].on_air_gain, Math.cos(Math.PI / 8));
	assert.equal(channels[2].on_air_gain, 0.75 * Math.cos(((1 - 0.25) * Math.PI) / 2));
	assert.equal(channels[3].on_air_gain, 0.5);
	assert.deepEqual(bundle.mixerState, sourceAfter);
	assert.deepEqual(mirror.mixer.headphones, sourceAfter.headphones);
	assert.deepEqual(mirror.mixer.booth, sourceAfter.booth);
	bundle.mixerState.crossfader = 0;
	assert.equal(buildMirror().mixer.channels[1].on_air_gain, 1);
	assert.ok(Math.abs(buildMirror().mixer.channels[2].on_air_gain) < 1e-12);
	bundle.mixerState.crossfader = 1;
	assert.ok(Math.abs(buildMirror().mixer.channels[1].on_air_gain) < 1e-12);
	assert.equal(buildMirror().mixer.channels[2].on_air_gain, 0.75);
	bundle.mixerState.crossfader = 0.25;
	setChannel(4, { fader: 1e-4 - 1e-6, assign: 'THRU' });
	assert.ok(Math.abs(buildMirror().mixer.channels[4].on_air_gain - 0.000099) < 1e-12);
	setChannel(4, { fader: 1e-4, assign: 'THRU' });
	assert.ok(Math.abs(buildMirror().mixer.channels[4].on_air_gain - 0.0001) < 1e-12);
});

test('uses each selected crossfader curve in the real mirror projection', () => {
	setChannel(1, { fader: 1, assign: 'A' });
	bundle.mixerState.crossfader = 0.25;
	for (const [curve, expected] of [
		['magic', Math.cos(Math.PI / 8)],
		['linear', 0.75],
		['sharp_cut', 1]
	]) {
		bundle.setCrossfaderCurveLaw(curve);
		assert.equal(buildMirror().mixer.channels[1].on_air_gain, expected, curve);
	}
	bundle.setCrossfaderCurveLaw('magic');
});

test('runs the produced document through the production resolver over a real Python bridge', async () => {
	const produced = freshDocument();
	const result = await resolverProbe(
		[0, 1, 2, 3, 4].map((observed_mono) => ({
			mirror: produced,
			observed_mono
		}))
	);
	const answers = result.answers;
	assert.deepEqual(
		answers.slice(0, 3).map((one) => [one.track, one.generation]),
		[
			[null, 0],
			[null, 0],
			[null, 0]
		]
	);
	assert.equal(answers[3].track.stable_id, 'synthetic-now-playing-track');
	assert.equal(answers[3].track.deck, 1);
	assert.equal(answers[3].generation, 1);
	assert.equal(answers[4].generation, 1);

	const missingRoom = structuredClone(produced);
	delete missingRoom.room_output;
	const missingGain = structuredClone(produced);
	delete missingGain.mixer.channels[1].on_air_gain;
	for (const mirror of [missingRoom, missingGain]) {
		const negative = await resolverProbe(
			[0, 3].map((observed_mono) => ({ mirror, observed_mono }))
		);
		assert.equal(negative.answers[1].track, null);
		assert.equal(negative.answers[1].generation, 0);
	}

	const negativeDocuments = [
		[
			'unknown speakers',
			(() => {
				loadDeckOne();
				setRoom({ known: false, on: false });
				bundle.mixerState.crossfader = 0;
				setChannel(1, { fader: 1, assign: 'THRU' });
				return buildMirror();
			})()
		],
		[
			'speakers off',
			(() => {
				loadDeckOne();
				setRoom({ known: true, on: false });
				bundle.mixerState.crossfader = 0;
				setChannel(1, { fader: 1, assign: 'THRU' });
				return buildMirror();
			})()
		],
		[
			'fader zero',
			(() => {
				loadDeckOne();
				setRoom({ known: true, on: true });
				bundle.mixerState.crossfader = 0;
				setChannel(1, { fader: 0, assign: 'THRU' });
				return buildMirror();
			})()
		],
		[
			'crossfader cut',
			(() => {
				loadDeckOne();
				setRoom({ known: true, on: true });
				bundle.mixerState.crossfader = 1;
				setChannel(1, { fader: 1, assign: 'A' });
				return buildMirror();
			})()
		]
	];
	for (const [name, mirror] of negativeDocuments) {
		const negative = await resolverProbe(
			[0, 1, 2, 3].map((observed_mono) => ({ mirror, observed_mono }))
		);
		assert.deepEqual(
			negative.answers.map((one) => [one.track, one.generation]),
			[
				[null, 0],
				[null, 0],
				[null, 0],
				[null, 0]
			],
			name
		);
	}
});

test('keeps the announced track when the produced page closes its channel or speakers', async () => {
	const on = freshDocument();
	setChannel(1, { fader: 0, assign: 'THRU' });
	const faderClosed = buildMirror();
	setChannel(1, { fader: 1, assign: 'THRU' });
	setRoom({ known: true, on: false });
	const speakersOff = buildMirror();
	const result = await resolverProbe([
		{ mirror: on, observed_mono: 0 },
		{ mirror: on, observed_mono: 3 },
		{ mirror: faderClosed, observed_mono: 4 },
		{ mirror: speakersOff, observed_mono: 5 }
	]);
	assert.equal(result.answers[1].generation, 1);
	assert.equal(result.answers[2].track.stable_id, 'synthetic-now-playing-track');
	assert.equal(result.answers[3].track.stable_id, 'synthetic-now-playing-track');
	assert.equal(result.answers[3].generation, 1);
});

test('holds one room-speaker ticker across mirror install and releases it idempotently', async () => {
	const priorFetch = globalThis.fetch;
	const priorWindow = globalThis.window;
	const priorWorker = globalThis.Worker;
	const priorDocument = globalThis.document;
	let tickerStops = 0;
	let speakerGetCount = 0;
	let resolveInitialSpeakerGet;
	let uninstall = null;
	let linkHolder = null;
	let failedGetHolder = null;
	globalThis.fetch = async (input) => {
		if (String(input).endsWith('/b2b/speakers')) {
			speakerGetCount += 1;
			if (speakerGetCount === 1) {
				return new Promise((resolve) => {
					resolveInitialSpeakerGet = resolve;
				});
			}
			throw new Error('initial speaker GET unavailable');
		}
		if (String(input).endsWith('/ui-mirror/lease')) {
			return new Response(JSON.stringify({ held: false, holder: null }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			});
		}
		return new Response(JSON.stringify({ held: false, holder: null }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	};
	globalThis.Worker = class {
		set onmessage(handler) {
			this.handler = handler;
		}
		postMessage() {}
		terminate() {
			tickerStops += 1;
		}
	};
	globalThis.window = {
		localStorage: storage,
		addEventListener: () => {},
		removeEventListener: () => {}
	};
	globalThis.document = {
		querySelectorAll: () => [],
		visibilityState: 'visible',
		addEventListener: () => {},
		removeEventListener: () => {}
	};
	const leadership = {
		snapshot: () => ({ role: 'follower', reason: 'another-tab', leaseHolder: null }),
		subscribe: () => () => {},
		isLeader: () => false,
		isConfirmedLeader: () => false,
		holdsLocalLock: () => false
	};
	try {
		uninstall = bundle.installUiMirror(leadership);
		linkHolder = bundle.startRoomSpeakersSync();
		await new Promise((resolve) => setImmediate(resolve));
		assert.equal(bundle.roomSpeakers.known, false);
		assert.equal(
			buildMirror().room_output,
			null,
			'the mirror stays unknown before its first speaker answer'
		);
		resolveInitialSpeakerGet(
			new Response(JSON.stringify({ speakers_on: true, source: 'stored' }), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			})
		);
		await new Promise((resolve) => setImmediate(resolve));
		assert.equal(bundle.roomSpeakers.known, true);
		assert.equal(buildMirror().room_output.speakers_on, true);
		assert.equal(bundle.roomSpeakersPollHome(), 'worker');
		await uninstall();
		uninstall = null;
		assert.equal(
			bundle.roomSpeakersPollHome(),
			'worker',
			'the LINK holder keeps the shared ticker alive'
		);
		assert.equal(tickerStops, 1, 'only the mirror publish ticker stopped with its holder');
		linkHolder();
		linkHolder();
		linkHolder = null;
		assert.equal(bundle.roomSpeakersPollHome(), null);
		assert.equal(
			tickerStops,
			2,
			'the shared speaker ticker stops after the second holder releases'
		);

		setRoom({ known: false, on: false });
		failedGetHolder = bundle.startRoomSpeakersSync();
		await new Promise((resolve) => setImmediate(resolve));
		assert.equal(
			bundle.roomSpeakers.known,
			false,
			'a failed initial GET does not invent a known state'
		);
		assert.equal(buildMirror().room_output, null);
		failedGetHolder();
		failedGetHolder = null;
		assert.equal(bundle.roomSpeakersPollHome(), null);
		assert.equal(tickerStops, 3);
	} finally {
		if (uninstall !== null) {
			try {
				await uninstall();
			} catch {
				// Preserve the assertion failure while still releasing the mirror holder.
			}
		}
		linkHolder?.();
		failedGetHolder?.();
		globalThis.fetch = priorFetch;
		globalThis.window = priorWindow;
		globalThis.Worker = priorWorker;
		globalThis.document = priorDocument;
	}
});
