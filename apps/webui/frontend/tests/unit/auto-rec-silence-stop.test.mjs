// [if] auto-REC owns S and silence reaches the limit [then] stop S once, [else stop].
// [if] REC is manual, disabled, inactive or replaced [then] never stop it, [else stop].
// [if] stop fails [then] report once without retrying, [else stop].
import assert from 'node:assert/strict';
import { afterEach, before, beforeEach, test } from 'node:test';
import { setImmediate as immediate } from 'node:timers/promises';
import { loadTypeScriptModule } from './load-typescript.mjs';

const original = Object.fromEntries(
	['fetch', 'window', 'performance', 'setTimeout', 'clearTimeout'].map((key) => [
		key,
		globalThis[key]
	])
);
const originalError = console.error;
const originalWarn = console.warn;
let autoRec;
let now, scheduled, errors, warnings, stops, starts, settingsReads;
let minutes,
	status,
	state,
	startSource,
	startId,
	startFailure,
	stopFailure,
	settingFailure,
	statusFailure;
let settingsGate, statusGate, stopGate;

before(async () => {
	autoRec = await loadTypeScriptModule('src/lib/sets/auto-rec.ts', {
		viteApiBase: 'https://auto-rec.example.test'
	});
});

const flush = async () => {
	for (let i = 0; i < 12; i += 1) await immediate();
};
const deferred = () => {
	let resolve;
	const promise = new Promise((done) => {
		resolve = done;
	});
	return { promise, resolve };
};
const recorder = (id = 'S') => ({
	active: id !== null,
	session_id: id,
	owned: true,
	pid: 1,
	recoverable: false,
	capture: id === null ? 'none' : 'recording',
	capture_source: 'none'
});

beforeEach(() => {
	autoRec.resetSetAutoRecSession();
	autoRec.setSetAutoRecEnabledForTest(true);
	now = 0;
	scheduled = new Map();
	errors = [];
	warnings = [];
	stops = [];
	starts = 0;
	settingsReads = 0;
	minutes = 10;
	status = recorder(null);
	startSource = 'none';
	startId = 'S';
	startFailure = stopFailure = settingFailure = statusFailure = false;
	settingsGate = statusGate = stopGate = null;
	state = {
		decks: Object.fromEntries(
			[1, 2, 3, 4].map((id) => [
				id,
				{
					audible: false,
					stems: { status: 'unavailable', layout: null }
				}
			])
		),
		mixer: {
			master: 1,
			crossfader: 0.5,
			channels: Object.fromEntries(
				[1, 2, 3, 4].map((id) => [id, { trim: 0.5, fader: 1, assign: 'thru' }])
			)
		}
	};
	const page = new EventTarget();
	page.location = { search: '' };
	page.musicDjToolsPerformance = { query: () => state };
	globalThis.window = page;
	globalThis.performance = { now: () => now };
	let nextTimer = 0;
	globalThis.setTimeout = (callback, delay) => {
		const id = ++nextTimer;
		scheduled.set(id, { callback, at: now + delay });
		return id;
	};
	globalThis.clearTimeout = (id) => scheduled.delete(id);
	console.error = (...args) => errors.push(args);
	console.warn = (...args) => warnings.push(args);
	globalThis.fetch = async (request) => {
		const path = new URL(request.url).pathname;
		// Synthesized dependency payloads; the real auto-REC, timer and audibility code runs.
		if (path === '/api/v1/flags') {
			return Response.json({ flags: [], build_profile: 'full', sandboxed: false });
		}
		if (path === '/api/sets/recorder/auto-start') return Response.json({ enabled: true });
		if (path === '/api/sets/recorder/remembered-input') {
			return Response.json({ remembered: { kind: 'none', name: null } });
		}
		if (path === '/api/sets/recorder/start') {
			starts += 1;
			if (startFailure) throw new Error('start failed');
			status = { ...recorder(startId), capture_source: startSource };
			return Response.json(status, { status: 201 });
		}
		if (path === '/api/sets/recorder/auto') {
			settingsReads += 1;
			if (settingsGate) await settingsGate.promise;
			if (settingFailure) throw new Error('settings read failed');
			return Response.json({ silence_stop_min: minutes });
		}
		if (path === '/api/sets/recorder') {
			if (statusGate) await statusGate.promise;
			if (statusFailure) throw new Error('status read failed');
			return Response.json(status);
		}
		if (path.endsWith('/stop')) {
			stops.push(path);
			if (stopGate) await stopGate.promise;
			if (stopFailure) throw new Error('stop failed');
			status = recorder(null);
			return Response.json(status);
		}
		throw new Error(`unexpected fetch ${request.method} ${path}`);
	};
});

afterEach(() => {
	autoRec.resetSetAutoRecSession();
	for (const [key, value] of Object.entries(original)) {
		if (value === undefined) delete globalThis[key];
		else globalThis[key] = value;
	}
	console.error = originalError;
	console.warn = originalWarn;
});

async function start() {
	autoRec.maybeStartAutoRecOnFirstPlay();
	await flush();
}

async function advance(to) {
	now = to;
	for (const [id, timer] of [...scheduled]) {
		if (timer.at <= now) {
			scheduled.delete(id);
			timer.callback();
		}
	}
	await flush();
}

test('ten silent minutes stop the auto-started tracklist session exactly once', async () => {
	await start();
	assert.equal(starts, 1);
	assert.equal(settingsReads, 1);
	await advance(599_000);
	assert.deepEqual(stops, []);
	await advance(600_000);
	assert.deepEqual(stops, ['/api/sets/recorder/S/stop']);
	await advance(3_600_000);
	assert.equal(stops.length, 1);
	assert.equal(scheduled.size, 0);
	assert.deepEqual(errors, []);
});

for (const deck of [1, 2, 3, 4]) {
	test(`heard deck ${deck} resets the silence interval`, async () => {
		await start();
		state.decks[deck].audible = true;
		await advance(540_000);
		state.decks[deck].audible = false;
		await advance(1_139_000);
		assert.equal(stops.length, 0);
		await advance(1_140_000);
		assert.equal(stops.length, 1);
	});
}

test('a transport-audible deck with its fader down is silence', async () => {
	state.decks[4].audible = true;
	state.mixer.channels[4].fader = 0;
	await start();
	await advance(600_000);
	assert.equal(stops.length, 1);
});

test('external routing uses room audibility rather than the internal master', async () => {
	window.location.search = '?extroute=4:1';
	state.mixer.master = 0;
	state.decks[4].audible = true;
	await start();
	await advance(600_000);
	assert.equal(stops.length, 0);
	state.decks[4].audible = false;
	await advance(1_200_000);
	assert.equal(stops.length, 1);
});

test('manual REC never arms a sampler', async () => {
	status = recorder('manual');
	await start();
	await advance(3_600_000);
	assert.equal(starts, 0);
	assert.equal(settingsReads, 0);
	assert.equal(scheduled.size, 0);
	assert.deepEqual(stops, []);
});

test('null setting disables sampling and stop', async () => {
	minutes = null;
	await start();
	await advance(3_600_000);
	assert.equal(scheduled.size, 0);
	assert.deepEqual(stops, []);
});

for (const replacement of [recorder(null), recorder('manual'), { ...recorder(), owned: false }]) {
	test(`inactive/replaced/unowned status retires S: ${JSON.stringify(replacement)}`, async () => {
		await start();
		status = replacement;
		await advance(1000);
		status = recorder('manual');
		await advance(600_000);
		assert.equal(scheduled.size, 0);
		assert.deepEqual(stops, []);
	});
}

test('failed stop is reported once and is never retried while pending or after rejection', async () => {
	stopFailure = true;
	stopGate = deferred();
	await start();
	await advance(600_000);
	await advance(1_200_000);
	assert.equal(stops.length, 1);
	assert.equal(errors.length, 0);
	stopGate.resolve();
	await flush();
	await advance(1_800_000);
	assert.equal(stops.length, 1);
	assert.equal(errors.length, 1);
	assert.match(errors[0][0], /auto-REC silence stop.*S/);
});

for (const boundary of ['reset', 'pagehide', 'ipc removal', 'SPA retirement']) {
	test(`${boundary} cancels sampling`, async () => {
		await start();
		if (boundary === 'reset') autoRec.resetSetAutoRecSession();
		else if (boundary === 'pagehide') window.dispatchEvent(new Event('pagehide'));
		else if (boundary === 'SPA retirement') autoRec.retireSetAutoRecSession();
		else delete window.musicDjToolsPerformance;
		await advance(600_000);
		assert.deepEqual(stops, []);
		assert.equal(scheduled.size, 0);
	});
}

test('reset while settings are pending cannot arm a stale session; the next one can arm', async () => {
	settingsGate = deferred();
	await start();
	autoRec.resetSetAutoRecSession();
	settingsGate.resolve();
	await flush();
	assert.equal(scheduled.size, 0);
	status = recorder(null);
	settingsGate = null;
	startId = 'T';
	await start();
	await advance(600_000);
	assert.deepEqual(stops, ['/api/sets/recorder/T/stop']);
});

for (const boundary of ['reset', 'pagehide', 'replacement', 'SPA retirement']) {
	test(`${boundary} during final status read prevents a late stop`, async () => {
		await start();
		statusGate = deferred();
		await advance(600_000);
		if (boundary === 'reset') autoRec.resetSetAutoRecSession();
		else if (boundary === 'pagehide') window.dispatchEvent(new Event('pagehide'));
		else if (boundary === 'SPA retirement') autoRec.retireSetAutoRecSession();
		else status = recorder('manual');
		statusGate.resolve();
		await flush();
		assert.deepEqual(stops, []);
		assert.equal(scheduled.size, 0);
	});
}

test('reset during initial status read cancels a stale start', async () => {
	statusGate = deferred();
	await start();
	autoRec.resetSetAutoRecSession();
	statusGate.resolve();
	await flush();
	assert.equal(starts, 0);
});

for (const kind of ['settings', 'status']) {
	test(`${kind} failure reports once and retires sampling`, async () => {
		if (kind === 'settings') settingFailure = true;
		await start();
		if (kind === 'status') statusFailure = true;
		await advance(1000);
		await advance(600_000);
		assert.equal(errors.length, 1);
		assert.equal(scheduled.size, 0);
		assert.deepEqual(stops, []);
	});
}

test('a start without a session id never reads settings or arms a timer', async () => {
	startId = null;
	await start();
	assert.equal(settingsReads, 0);
	assert.equal(scheduled.size, 0);
});

test('a failed start never reads settings or arms a timer', async () => {
	startFailure = true;
	await start();
	assert.equal(settingsReads, 0);
	assert.equal(scheduled.size, 0);
	assert.equal(warnings.length, 1);
});

for (const source of ['loopback', 'external']) {
	test(`auto-started ${source} recording also stops on silence`, async () => {
		startSource = source;
		await start();
		await advance(600_000);
		assert.deepEqual(stops, ['/api/sets/recorder/S/stop']);
	});
}

test('pagehide while settings are pending prevents a late sampler', async () => {
	settingsGate = deferred();
	await start();
	window.dispatchEvent(new Event('pagehide'));
	settingsGate.resolve();
	await flush();
	await advance(600_000);
	assert.equal(scheduled.size, 0);
	assert.deepEqual(stops, []);
});

test('SPA retirement cancels pending settings while its IPC remains queryable', async () => {
	settingsGate = deferred();
	await start();
	const retainedIpc = window.musicDjToolsPerformance;
	autoRec.retireSetAutoRecSession();
	settingsGate.resolve();
	await flush();
	assert.equal(window.musicDjToolsPerformance, retainedIpc);
	assert.equal(retainedIpc.query(), state);
	await advance(600_000);
	assert.equal(scheduled.size, 0);
	assert.deepEqual(stops, []);
	// Deferred cleanup can still dispatch commands through the old IPC.
	status = recorder(null);
	await start();
	assert.equal(starts, 1, 'a retired page cannot start another recording');
	autoRec.resetSetAutoRecSession();
	settingsGate = null;
	startId = 'T';
	await start();
	await advance(1_200_000);
	assert.deepEqual(stops, ['/api/sets/recorder/T/stop']);
});

test('SPA retirement during initial status read cancels a stale start', async () => {
	statusGate = deferred();
	await start();
	autoRec.retireSetAutoRecSession();
	statusGate.resolve();
	await flush();
	assert.equal(starts, 0);
	assert.equal(scheduled.size, 0);
});
