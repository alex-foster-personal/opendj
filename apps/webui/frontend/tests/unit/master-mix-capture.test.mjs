import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';

import { readFrontendSource } from './engine-source.mjs';
import { loadTypeScriptModule } from './load-typescript.mjs';

/**
 * SET-12: "Master mix (internal)" set recording, the page half.
 *
 * Two subjects, both run for real:
 * - master-capture-processor.js, the AudioWorklet that taps the master bus,
 *   evaluated byte for byte under a faked worklet scope (as the xrun sentinel
 *   tests do): int16 conversion, chunking, silence for an idle bus, the flush,
 *   and that steady state allocates nothing on the audio thread;
 * - master-mix-capture.ts, which posts the chunks in order and fails loudly.
 *
 * Regression lines:
 * - if a quantum allocates once the pool is warm then the audio thread pays GC
 * - if a stopped bus writes nothing then the WAV drifts from the set's time
 * - if a refused chunk is skipped instead of stopping the tap then the set has a hole
 * - if chunks post out of order or with a reused seq then the daemon refuses the set
 */

const API_BASE = 'https://master-mix.example.test';
const ENGINE_STUB = fileURLToPath(new URL('./fixtures/master-mix-engine-stub.ts', import.meta.url));
const RUST_MODE_STUB = fileURLToPath(
	new URL('./fixtures/master-mix-rust-mode-stub.ts', import.meta.url)
);

// --------------------------------------------------------------------------
// the worklet, under a faked AudioWorkletGlobalScope
// --------------------------------------------------------------------------

let allocations = 0;
let Processor;
const originalAudioWorkletNode = globalThis.AudioWorkletNode;

function installWorkletScope() {
	const RealInt16Array = Int16Array;
	// Count every `new Int16Array` the processor makes inside process(), the
	// audio-thread path (a returned buffer's view is made on a port message, not
	// per quantum); the shipped text looks
	// the global up at call time, so this sees exactly its allocations.
	const Counting = new Proxy(RealInt16Array, {
		construct(target, args) {
			if (globalThis.__countAllocations) allocations += 1;
			return Reflect.construct(target, args);
		}
	});
	globalThis.AudioWorkletProcessor = class {
		constructor() {
			this.__posts = [];
			this.port = {
				onmessage: null,
				postMessage: (message, transfer) => this.__posts.push({ message, transfer })
			};
		}
	};
	let registered = null;
	globalThis.registerProcessor = (name, ctor) => (registered = { name, ctor });
	// eslint-disable-next-line no-new-func -- the point is to run the shipped text
	new Function('Int16Array', readFrontendSource('src/lib/sets/master-capture-processor.js'))(
		Counting
	);
	assert.equal(
		registered?.name,
		'mdt-master-capture',
		'if it stops registering, every test below drives nothing'
	);
	return registered.ctor;
}

function quantum(left, right = left) {
	return [[Float32Array.from(left), Float32Array.from(right)]];
}

function constant(value, frames = 128) {
	return new Array(frames).fill(value);
}

before(() => {
	Processor = installWorkletScope();
});

test('the worklet refuses a chunk size it cannot honour', () => {
	assert.throws(
		() => new Processor({ processorOptions: { chunkFrames: 64 } }),
		/chunkFrames >= 128/
	);
	assert.throws(() => new Processor({ processorOptions: {} }), /chunkFrames/);
});

test('the worklet writes interleaved int16 stereo, clamped, one transfer per full chunk', () => {
	const p = new Processor({ processorOptions: { chunkFrames: 256 } });
	assert.equal(p.process(quantum(constant(0.5), constant(-2))), true);
	assert.equal(p.__posts.length, 0, 'half a chunk must not post');
	p.process(quantum(constant(1), constant(Number.NaN)));
	assert.equal(p.__posts.length, 1);
	const { message, transfer } = p.__posts[0];
	assert.equal(message.frames, 256);
	assert.deepEqual(transfer, [message.pcm], 'the chunk is transferred, not copied');
	const pcm = new Int16Array(message.pcm);
	assert.deepEqual([pcm[0], pcm[1]], [16384, -32767]);
	assert.deepEqual([pcm[256], pcm[257]], [32767, 0]);
});

test('an idle master bus (no active input) is recorded as silence, so time keeps running', () => {
	const p = new Processor({ processorOptions: { chunkFrames: 128 } });
	p.process([[]]);
	p.process([]);
	assert.equal(p.__posts.length, 2);
	for (const { message } of p.__posts) {
		assert.equal(message.frames, 128);
		assert.ok(new Int16Array(message.pcm).every((v) => v === 0));
	}
});

test('steady state allocates nothing per quantum once the main thread returns buffers', () => {
	const p = new Processor({ processorOptions: { chunkFrames: 256 } });
	const run = (input) => {
		globalThis.__countAllocations = true;
		try {
			return p.process(input);
		} finally {
			globalThis.__countAllocations = false;
		}
	};
	const returnPosted = () => {
		while (p.__posts.length > 0) p.port.onmessage({ data: { reuse: p.__posts.pop().message.pcm } });
	};
	run(quantum(constant(0.1)));
	run(quantum(constant(0.1)));
	returnPosted();
	const before = allocations;
	for (let i = 0; i < 2000; i += 1) {
		run(quantum(constant(0.1)));
		returnPosted();
	}
	assert.equal(allocations - before, 0, 'a warm pool must cover every chunk');
	// Control: with nothing returned, the pool runs dry and it must allocate.
	const dry = new Processor({ processorOptions: { chunkFrames: 128 } });
	const beforeDry = allocations;
	globalThis.__countAllocations = true;
	dry.process(quantum(constant(0.1)));
	globalThis.__countAllocations = false;
	assert.equal(allocations - beforeDry, 1);
});

test('flush posts the partial chunk, then says so, then the processor ends', () => {
	const p = new Processor({ processorOptions: { chunkFrames: 1024 } });
	p.process(quantum(constant(0.25)));
	p.port.onmessage({ data: { flush: true } });
	assert.deepEqual(
		p.__posts.map(({ message }) => (message.flushed ? 'flushed' : message.frames)),
		[128, 'flushed']
	);
	assert.equal(p.process(quantum(constant(0.25))), false);
});

test('audio-thread cost of the tap is a small fraction of the 128-frame budget (measured)', () => {
	const p = new Processor({ processorOptions: { chunkFrames: 24000 } });
	const input = quantum(Array.from({ length: 128 }, (_, i) => Math.sin(i / 9) * 0.8));
	for (let i = 0; i < 2000; i += 1) p.process(input);
	const runs = 20000;
	const start = process.hrtime.bigint();
	for (let i = 0; i < runs; i += 1) {
		p.process(input);
		if (p.__posts.length > 0) p.port.onmessage({ data: { reuse: p.__posts.pop().message.pcm } });
	}
	const nsPerQuantum = Number(process.hrtime.bigint() - start) / runs;
	const budgetNs = (128 / 48000) * 1e9;
	console.log(
		`master-capture process(): ${(nsPerQuantum / 1000).toFixed(2)} us per 128-frame quantum, ` +
			`${((nsPerQuantum / budgetNs) * 100).toFixed(3)}% of the ${(budgetNs / 1000).toFixed(0)} us budget at 48 kHz`
	);
	assert.ok(nsPerQuantum < budgetNs * 0.05, `tap costs ${nsPerQuantum} ns per quantum`);
});

// --------------------------------------------------------------------------
// the main-thread capture: ordered posts, loud failure, clean stop
// --------------------------------------------------------------------------

let capture;

class FakePort {
	constructor() {
		this.onmessage = null;
		this.sent = [];
		this.listeners = [];
	}
	postMessage(message) {
		this.sent.push(message);
		if (message.flush)
			queueMicrotask(() => this.listeners.forEach((l) => l({ data: { flushed: true } })));
	}
	addEventListener(_type, listener) {
		this.listeners.push(listener);
	}
	start() {}
	emit(data) {
		this.onmessage?.({ data });
	}
}

function fakeGraph({ addModule = async () => {} } = {}) {
	const worklets = [];
	const connections = [];
	const node = {
		connect: (to) => connections.push(['master', to]),
		disconnect: (to) => connections.push(['master-off', to])
	};
	const context = {
		state: 'running',
		sampleRate: 48000,
		destination: { name: 'destination' },
		audioWorklet: { addModule },
		resume: async () => {},
		createGain: () => ({ gain: { value: 1 }, connect: (to) => to, disconnect: () => {} })
	};
	globalThis.AudioWorkletNode = class {
		constructor(ctx, name, options) {
			this.name = name;
			this.options = options;
			this.port = new FakePort();
			worklets.push(this);
		}
		connect(to) {
			return to;
		}
		disconnect() {}
	};
	return { context, node, worklets, connections };
}

function chunk(frames) {
	return { pcm: new ArrayBuffer(frames * 4), frames };
}

async function settle() {
	for (let i = 0; i < 10; i += 1) await new Promise((r) => setTimeout(r, 0));
}

before(async () => {
	capture = await loadTypeScriptModule('tests/unit/fixtures/master-mix-capture-entry.ts', {
		viteApiBase: API_BASE,
		alias: {
			'$lib/rb/audio-engine.svelte': ENGINE_STUB,
			'$lib/audio-engine/rust-mode.svelte': RUST_MODE_STUB
		}
	});
});

after(() => {
	if (originalAudioWorkletNode === undefined) delete globalThis.AudioWorkletNode;
	else globalThis.AudioWorkletNode = originalAudioWorkletNode;
});

test('chunks post in order, as raw PCM, to the session with stream, seq and rate', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const posts = [];
	const post = async (url, init) => {
		posts.push({
			url,
			method: init.method,
			type: init.headers['content-type'],
			bytes: init.body.byteLength
		});
		return new Response(null, { status: 204 });
	};
	const handle = await capture.startMasterMixCapture('2026-10-06T03-00-00', assert.fail, post);
	const [worklet] = graph.worklets;
	assert.equal(worklet.name, 'mdt-master-capture');
	assert.equal(worklet.options.processorOptions.chunkFrames, 24000);
	assert.equal(worklet.options.channelCount, 2);
	assert.deepEqual(capture.builds.at(0), true, 'the first tap builds the graph if it has to');
	worklet.port.emit(chunk(24000));
	worklet.port.emit(chunk(24000));
	await settle();
	const stats = await handle.stop();
	// Exactly what was posted: the daemon checks the WAV against this count.
	assert.equal(stats.frames_sent, 48000);
	assert.equal(stats.chunks_sent, 2);
	assert.equal(
		stats.frames_sent * 4,
		posts.reduce((n, p) => n + p.bytes, 0)
	);
	assert.ok(stats.tap_started_ms > 0 && stats.tap_stopped_ms >= stats.tap_started_ms);
	assert.equal(globalThis.__mdtMasterMix.frames_sent, 48000);
	const urls = posts.map((p) => new URL(p.url));
	assert.deepEqual(
		urls.map((u) => [
			u.origin + u.pathname,
			u.searchParams.get('seq'),
			u.searchParams.get('sample_rate')
		]),
		[
			[`${API_BASE}/api/sets/recorder/2026-10-06T03-00-00/master-pcm`, '0', '48000'],
			[`${API_BASE}/api/sets/recorder/2026-10-06T03-00-00/master-pcm`, '1', '48000']
		]
	);
	assert.equal(new Set(urls.map((u) => u.searchParams.get('stream'))).size, 1);
	assert.deepEqual(
		posts.map((p) => [p.method, p.type, p.bytes]),
		Array(2).fill(['POST', 'application/octet-stream', 96000])
	);
	// Each posted buffer goes back to the worklet's pool, and stop flushed it.
	assert.equal(worklet.port.sent.filter((m) => m.reuse).length, 2);
	assert.ok(worklet.port.sent.some((m) => m.flush === true));
});

test('a refused chunk stops the tap and says why, and nothing after it is posted', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const posted = [];
	const failures = [];
	const post = async (url) => {
		posted.push(new URL(url).searchParams.get('seq'));
		return posted.length === 1
			? new Response(null, { status: 204 })
			: new Response('chunk 1 arrived where 2 was expected', { status: 409 });
	};
	await capture.startMasterMixCapture('S', (why) => failures.push(why), post);
	const [worklet] = graph.worklets;
	worklet.port.emit(chunk(100));
	worklet.port.emit(chunk(100));
	await settle();
	worklet.port.emit(chunk(100));
	await settle();
	assert.deepEqual(posted, ['0', '1']);
	assert.equal(failures.length, 1);
	assert.match(failures[0], /refused master-mix audio \(409\): chunk 1/);
	assert.equal(worklet.port.onmessage, null, 'the failed tap is detached');
});

test('a backlog the daemon cannot drain fails the tap instead of buffering forever', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const failures = [];
	const post = () => new Promise(() => {});
	await capture.startMasterMixCapture('S', (why) => failures.push(why), post);
	for (let i = 0; i <= capture.MAX_QUEUED_CHUNKS + 1; i += 1)
		graph.worklets[0].port.emit(chunk(10));
	assert.equal(failures.length, 1);
	assert.match(failures[0], /fell .* behind the master mix/);
});

test('no master bus, or a context that will not run, rejects the start and attaches nothing', async () => {
	capture.setMasterMixTapPoint(null);
	await assert.rejects(
		capture.startMasterMixCapture('S', assert.fail, assert.fail),
		/no master bus/
	);
	const graph = fakeGraph();
	graph.context.state = 'suspended';
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	await assert.rejects(
		capture.startMasterMixCapture('S', assert.fail, assert.fail),
		/will not run \(suspended\)/
	);
	assert.equal(graph.worklets.length, 0);
});

test('the chunk URL and size are what the daemon route expects', () => {
	assert.equal(capture.chunkFramesFor(44100), 22050);
	assert.equal(
		capture.masterPcmUrl('', '2026-10-06T03-00-00', 'a b', 3, 48000),
		'/api/sets/recorder/2026-10-06T03-00-00/master-pcm?stream=a+b&seq=3&sample_rate=48000'
	);
});

test('a chunk in flight at a clean stop is dropped quietly: no failure, the tap just ends', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const failures = [];
	let ended = 0;
	const post = async () =>
		new Response(JSON.stringify({ dropped: 'recording_stopped', session_id: 'S' }), {
			status: 200,
			headers: { 'content-type': 'application/json' }
		});
	await capture.startMasterMixCapture(
		'S',
		(why) => failures.push(why),
		post,
		() => (ended += 1)
	);
	const [worklet] = graph.worklets;
	worklet.port.emit(chunk(100));
	await settle();
	assert.deepEqual(failures, [], 'a clean stop is not an error (no toast)');
	assert.equal(ended, 1);
	assert.equal(worklet.port.onmessage, null, 'the tap is detached');
	// Control: a 200 that does not say it dropped the chunk is a contract break, loud.
	const loud = fakeGraph();
	capture.setMasterMixTapPoint({ context: loud.context, node: loud.node });
	const loudFailures = [];
	await capture.startMasterMixCapture(
		'S',
		(why) => loudFailures.push(why),
		async () => new Response('{}', { status: 200 })
	);
	loud.worklets[0].port.emit(chunk(100));
	await settle();
	assert.equal(loudFailures.length, 1);
});

test('the page runs one tap per recording, however many times it is asked (order + rail)', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const realFetch = globalThis.fetch;
	globalThis.fetch = async () => new Response(null, { status: 204 });
	try {
		const first = capture.ensureMasterMixCapture('S1');
		const second = capture.ensureMasterMixCapture('S1', () => {});
		assert.equal(first, second);
		await first;
		assert.equal(graph.worklets.length, 1);
		const stats = await capture.stopMasterMixCapture();
		assert.equal(stats.frames_sent, 0);
		assert.equal(await capture.stopMasterMixCapture(), null, 'nothing left running');
	} finally {
		globalThis.fetch = realFetch;
	}
});

test('a master start is pushed to the leader page as an agent order the executor handles', () => {
	const orders = readFrontendSource('src/lib/rb/agent-orders.ts');
	assert.match(
		orders,
		/if \(order\.type === 'record_master_tap'\) await _recordMasterTap\(order\)/
	);
	assert.match(orders, /ensureMasterMixCapture\(command\.session_id\)/);
	const chrome = readFrontendSource('src/lib/sets/performance-recorder-chrome.svelte.ts');
	assert.match(chrome, /m\s*\.ensureMasterMixCapture\(id,/);
	assert.doesNotMatch(chrome, /startMasterMixCapture/, 'the rail must not start a second tap');
});

test('a dropped answer during a stop ends the tap with no second post', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const posted = [];
	let release;
	const gate = new Promise((resolve) => (release = resolve));
	const post = async (url) => {
		posted.push(new URL(url).searchParams.get('seq'));
		await gate;
		return new Response(JSON.stringify({ dropped: 'recording_stopped', session_id: 'S' }), {
			status: 200
		});
	};
	const handle = await capture.startMasterMixCapture('S', assert.fail, post);
	const [worklet] = graph.worklets;
	worklet.port.emit(chunk(100));
	worklet.port.emit(chunk(100));
	worklet.port.emit(chunk(100));
	const stopping = handle.stop();
	await settle();
	release();
	await stopping;
	for (let i = 0; i < 5; i += 1) await settle();
	assert.deepEqual(posted, ['0'], 'the dropped answer ends the tap; nothing is sent again');
});

// ------------------------------------------------------------------------
// SET-12 root cause, reproduced: a start that timed out (503) left a tap that
// attached LATE and re-posted chunk 5 twenty-one times into the stopped
// recording. Two defects stacked: the graph-rebuild watch ran while the FIRST
// attach was still loading its module (tap still null), so it started a
// second tap whose orphaned worklet kept feeding the queue; and the old end()
// returned early once stopped, leaving that queue for the pump to re-kick.
// ------------------------------------------------------------------------

function gate() {
	let open;
	const promise = new Promise((resolve) => (open = resolve));
	return { promise, open };
}

test('a slow first attach starts ONE tap, never a second (the orphan that re-posted 21x)', async () => {
	const slow = gate();
	const graph = fakeGraph({ addModule: () => slow.promise });
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const posted = [];
	const post = async (url) => {
		posted.push(new URL(url).searchParams.get('seq'));
		return new Response(JSON.stringify({ dropped: 'recording_stopped', session_id: 'S' }), {
			status: 200
		});
	};
	const starting = capture.startMasterMixCapture('S', assert.fail, post);
	// Longer than the 1 s rebuild watch: the old code started a second tap here.
	await new Promise((resolve) => setTimeout(resolve, 1300));
	slow.open();
	await starting;
	await new Promise((resolve) => setTimeout(resolve, 1300));
	assert.equal(graph.worklets.length, 1, 'one capture, one worklet');
	// The recording was stopped: the first chunk is dropped, and that answer is
	// TERMINAL. Every later chunk the worklet emits is never posted.
	for (const worklet of graph.worklets) worklet.port.emit(chunk(100));
	await settle();
	for (const worklet of graph.worklets)
		for (let i = 0; i < 5; i += 1) worklet.port.emit(chunk(100));
	for (let i = 0; i < 5; i += 1) await settle();
	assert.deepEqual(posted, ['0'], 'zero retries after recording_stopped');
});

test('a start the recorder cancelled while the tap was attaching never posts a chunk', async () => {
	const slow = gate();
	const graph = fakeGraph({ addModule: () => slow.promise });
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const realFetch = globalThis.fetch;
	const posted = [];
	globalThis.fetch = async (url) => (posted.push(String(url)), new Response(null, { status: 204 }));
	try {
		const late = capture.ensureMasterMixCapture('C1');
		capture.cancelMasterMixCapture('C1');
		slow.open();
		// A typed cancel, which the REC rail keeps quiet: the 503 already said why.
		await assert.rejects(late, (error) => error instanceof capture.MasterMixCancelled);
		for (const worklet of graph.worklets) worklet.port.emit(chunk(100));
		await settle();
		assert.deepEqual(posted, [], 'zero chunks posted after the cancel');
		assert.equal(
			graph.worklets.every((w) => w.port.onmessage === null),
			true,
			'no live worklet'
		);
		// A tap order for it that arrives even later never starts at all.
		await assert.rejects(
			capture.ensureMasterMixCapture('C1'),
			(error) => error instanceof capture.MasterMixCancelled
		);
	} finally {
		globalThis.fetch = realFetch;
	}
});

test('a cancel that lands after the tap connected tears it down with zero further posts', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const realFetch = globalThis.fetch;
	const posted = [];
	globalThis.fetch = async (url) => (posted.push(String(url)), new Response(null, { status: 204 }));
	try {
		await capture.ensureMasterMixCapture('C2');
		capture.cancelMasterMixCapture('C2');
		for (const worklet of graph.worklets) worklet.port.emit(chunk(100));
		await settle();
		assert.deepEqual(posted, []);
	} finally {
		globalThis.fetch = realFetch;
	}
});

test('ownership loss tears down a connected tap quietly without flushing or posting later chunks', async () => {
	for (const response of [
		new Response(null, { status: 204 }),
		new Response('gone', { status: 409 })
	]) {
		const graph = fakeGraph();
		capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
		const posted = [];
		const failures = [];
		const first = gate();
		const realFetch = globalThis.fetch;
		globalThis.fetch = async (url) => {
			posted.push(new URL(url).searchParams.get('seq'));
			await first.promise;
			return response;
		};
		try {
			await capture.ensureMasterMixCapture('owned', (reason) => failures.push(reason));
			const [worklet] = graph.worklets;
			for (let i = 0; i < 5; i += 1) worklet.port.emit(chunk(100));
			await settle();
			capture.reconcileMasterMixCaptureOwnership(null);
			assert.equal(worklet.port.onmessage, null, 'ownership loss detaches the worklet');
			assert.equal(
				worklet.port.sent.some((message) => message.flush),
				false,
				'ownership loss never flushes'
			);
			assert.ok(
				graph.connections.some(([kind]) => kind === 'master-off'),
				'the graph link is removed'
			);

			// Reattach before the old request answers. Its completion must not clear
			// the replacement capture's clock origin.
			const replacementGraph = fakeGraph();
			capture.setMasterMixTapPoint({
				context: replacementGraph.context,
				node: replacementGraph.node
			});
			await capture.ensureMasterMixCapture('owned');
			const replacementOrigin = capture.masterMixOrigin();
			assert.ok(replacementOrigin);
			first.open();
			await settle();
			assert.deepEqual(posted, ['0'], 'queued chunks are discarded after ownership loss');
			assert.deepEqual(failures, [], 'ownership loss is not a capture failure');
			assert.equal(
				capture.masterMixOrigin(),
				replacementOrigin,
				'old completion cannot clear replacement origin'
			);
			assert.equal(replacementGraph.worklets[0].port.onmessage !== null, true);
			await capture.stopMasterMixCapture();
		} finally {
			globalThis.fetch = realFetch;
			await capture.stopMasterMixCapture();
		}
	}
});

test('ownership loss aborts an initial attach and discards its pending tap', async () => {
	const slow = gate();
	const graph = fakeGraph({ addModule: () => slow.promise });
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const starting = capture.ensureMasterMixCapture('pending-owned');
	await settle();
	capture.reconcileMasterMixCaptureOwnership('external');
	slow.open();
	await assert.rejects(starting, (error) => error instanceof capture.MasterMixCancelled);
	assert.equal(
		graph.worklets.every((worklet) => worklet.port.onmessage === null),
		true
	);
	assert.equal(await capture.stopMasterMixCapture(), null);
});

test('ownership reconciliation is idempotent and retains only the matching singleton', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	await capture.ensureMasterMixCapture('same');
	capture.reconcileMasterMixCaptureOwnership('same');
	capture.reconcileMasterMixCaptureOwnership('same');
	assert.equal(graph.worklets[0].port.onmessage !== null, true);
	capture.reconcileMasterMixCaptureOwnership('different');
	capture.reconcileMasterMixCaptureOwnership('different');
	assert.equal(graph.worklets[0].port.onmessage, null);
	assert.equal(await capture.stopMasterMixCapture(), null);
});

test('the order executor runs the pushed cancel', () => {
	const orders = readFrontendSource('src/lib/rb/agent-orders.ts');
	assert.match(orders, /order\.type === 'record_master_tap_cancel'/);
	assert.match(orders, /cancelMasterMixCapture\(String\(order\.session_id\)\)/);
});

test('a dropped answer is terminal even with chunks queued behind it: zero retries', async () => {
	const graph = fakeGraph();
	capture.setMasterMixTapPoint({ context: graph.context, node: graph.node });
	const first = gate();
	const posted = [];
	const post = async (url) => {
		posted.push(new URL(url).searchParams.get('seq'));
		if (posted.length === 1) await first.promise;
		return new Response(JSON.stringify({ dropped: 'recording_stopped', session_id: 'S' }), {
			status: 200
		});
	};
	const ended = [];
	await capture.startMasterMixCapture('S', assert.fail, post, () => ended.push(true));
	const [worklet] = graph.worklets;
	// Chunk 0 is in flight when the stop lands; chunks 1-4 queue behind it.
	for (let i = 0; i < 5; i += 1) worklet.port.emit(chunk(100));
	await settle();
	first.open();
	for (let i = 0; i < 5; i += 1) await settle();
	assert.deepEqual(posted, ['0'], 'the queued chunks are dropped, never posted');
	assert.equal(ended.length, 1, 'the tap ends once, quietly');
});

test('the REC rail stays quiet when the daemon cancels the tap, and still toasts a real failure', () => {
	const chrome = readFrontendSource('src/lib/sets/performance-recorder-chrome.svelte.ts');
	const quiet = chrome.indexOf('error instanceof m.MasterMixCancelled');
	const toast = chrome.indexOf('REC failed: the master mix could not be recorded');
	assert.ok(quiet > 0 && toast > quiet, 'the cancel is filtered before the failure toast');
	assert.match(
		chrome.slice(quiet, toast),
		/return;\s*}\s*throw error;/,
		'anything that is not a cancel still reaches the toast'
	);
});
