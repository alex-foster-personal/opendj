/** OJ-17088: execute real Svelte polling; only HTTP and the interval clock are controlled. */
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { loadRuneModule } from './load-rune-module.mjs';

const ENTRY = `
import { createDutyPoll } from '$lib/assistant/duty-poll.svelte';
import { createOjWorkPoll } from '$lib/assistant/oj-work-poll.svelte';
export function create(initial = []) {
 let open = $state(true);
 let refs = $state.raw(initial);
 let duty; let work;
 const dispose = $effect.root(() => {
  duty = createDutyPoll(() => open);
  work = createOjWorkPoll(() => open, () => refs, duty);
 });
 return { duty, work, dispose, setOpen(value) {open = value}, setRefs(value) {refs = value} };
}`;
const json = (body, status = 200) => new Response(JSON.stringify(body), { status });
const duty = (id) => ({
	id,
	kind: 'run_set',
	state: 'live',
	title: 'Set',
	line: 'Watching this set',
	watch_only: true,
	last_check_at: null,
	actions: 0
});
const job = (id, state = 'running') => ({
	job_id: id,
	state,
	returncode: state === 'running' ? null : state === 'done' ? 0 : 1
});
const settle = () => new Promise((resolve) => setTimeout(resolve, 25));
const deferred = () => {
	let resolve;
	const promise = new Promise((done) => {
		resolve = done;
	});
	return { promise, resolve };
};

async function harness(handler, refs = [], planFails = false) {
	const originalFetch = globalThis.fetch;
	const originalSetInterval = globalThis.setInterval;
	const originalClearInterval = globalThis.clearInterval;
	const timers = new Map();
	const calls = [];
	globalThis.fetch = async (input, options) => {
		const path = new URL(input).pathname;
		calls.push({ path, signal: options.signal });
		if (path.endsWith('/plan')) return planFails ? json({}, 503) : json({ title: null, steps: [] });
		return handler(path, options);
	};
	globalThis.setInterval = (callback) => {
		const id = Symbol('timer');
		timers.set(id, callback);
		return id;
	};
	globalThis.clearInterval = (id) => timers.delete(id);
	let controller;
	try {
		const module = await loadRuneModule(ENTRY);
		controller = module.create(refs);
		await settle();
	} catch (failure) {
		globalThis.fetch = originalFetch;
		globalThis.setInterval = originalSetInterval;
		globalThis.clearInterval = originalClearInterval;
		throw failure;
	}
	return {
		...controller,
		calls,
		timers,
		async tick() {
			for (const callback of [...timers.values()]) callback();
			await settle();
		},
		close() {
			controller.dispose();
			globalThis.fetch = originalFetch;
			globalThis.setInterval = originalSetInterval;
			globalThis.clearInterval = originalClearInterval;
		}
	};
}

test('new duty waits for a read issued after its reference, then an empty list removes it', async () => {
	let pending = null;
	let live = [];
	const h = await harness(() => pending?.promise ?? json({ duties: live }));
	try {
		assert.equal(h.duty.loaded, true);
		const oldGeneration = h.duty.generation;
		pending = deferred();
		h.setRefs([{ kind: 'duty', id: 'new' }]);
		await settle();
		assert.notEqual(
			h.work.states['duty:new']?.live,
			false,
			'an older empty snapshot is not completion'
		);
		assert.equal(h.duty.generation, oldGeneration);
		live = [duty('new')];
		pending.resolve(json({ duties: live }));
		pending = null;
		await settle();
		assert.equal(h.work.states['duty:new'].live, true);
		live = [];
		await h.tick();
		assert.equal(h.work.states['duty:new'].live, false);
	} finally {
		h.close();
	}
});

test('unknown initial duty read and transient failure retain Check; refresh reads immediately', async () => {
	const first = deferred();
	let result = first.promise;
	const h = await harness(() => result, [{ kind: 'duty', id: 'one' }]);
	try {
		assert.equal(h.duty.loaded, false);
		assert.notEqual(h.work.states['duty:one']?.live, false);
		result = json({ duties: [duty('one')] });
		const before = h.calls.length;
		h.duty.refresh();
		await settle();
		assert.ok(h.calls.length > before);
		assert.equal(h.work.states['duty:one'].live, true);
		result = Promise.resolve(json({}, 503));
		await h.tick();
		assert.equal(h.work.states['duty:one'].live, true);
		assert.match(h.work.states['duty:one'].error, /503/);
		first.resolve(json({ duties: [] }));
		await settle();
		assert.equal(
			h.work.states['duty:one'].live,
			true,
			'superseded read cannot overwrite fresh state'
		);
	} finally {
		h.close();
	}
});

test('plan failures do not discard an authoritative duty list', async () => {
	const h = await harness(
		() => json({ duties: [duty('one')] }),
		[{ kind: 'duty', id: 'one' }],
		true
	);
	try {
		assert.equal(h.work.states['duty:one'].live, true);
		assert.equal(h.duty.loaded, true);
		assert.match(h.duty.error, /503/);
	} finally {
		h.close();
	}
});

for (const terminal of ['done', 'failed', '404']) {
	test(`referenced job ${terminal} removes only that Check and stops further reads`, async () => {
		let state = 'running';
		const h = await harness(
			(path) => {
				if (path.endsWith('/duties')) return json({ duties: [] });
				const id = decodeURIComponent(path.split('/').at(-1));
				return state === '404' && id === 'job/a'
					? json({}, 404)
					: json(job(id, id === 'job/a' ? state : 'running'));
			},
			[
				{ kind: 'stems_job', id: 'job/a' },
				{ kind: 'stems_job', id: 'other' },
				{ kind: 'stems_job', id: 'other' }
			]
		);
		try {
			assert.equal(
				h.calls.filter(({ path }) => path.endsWith('/other')).length,
				1,
				'deduplicate references'
			);
			assert.ok(
				h.calls.some(({ path }) => path.endsWith('/job%2Fa')),
				'fixed endpoint encodes the target'
			);
			state = terminal;
			await h.tick();
			assert.equal(h.work.states['stems_job:job/a'].live, false);
			assert.equal(h.work.states['stems_job:other'].live, true);
			const count = h.calls.filter(({ path }) => path.endsWith('/job%2Fa')).length;
			await h.tick();
			assert.equal(h.calls.filter(({ path }) => path.endsWith('/job%2Fa')).length, count);
		} finally {
			h.close();
		}
	});
}

test('network errors and malformed job states retain liveness with an explicit error', async () => {
	let outcome = 'running';
	const h = await harness(
		(path) => {
			if (path.endsWith('/duties')) return json({ duties: [] });
			if (outcome === 'network') throw new Error('offline');
			return json(job('one', outcome));
		},
		[{ kind: 'stems_job', id: 'one' }]
	);
	try {
		outcome = 'network';
		await h.tick();
		assert.equal(h.work.states['stems_job:one'].live, true);
		assert.match(h.work.states['stems_job:one'].error, /offline/);
		outcome = 'unexpected';
		await h.tick();
		assert.equal(h.work.states['stems_job:one'].live, true);
		assert.ok(h.work.states['stems_job:one'].error);
	} finally {
		h.close();
	}
});

test('close and reference removal abort in-flight reads and dispose timers; late responses are ignored', async () => {
	const pending = deferred();
	const h = await harness(
		(path) => (path.endsWith('/duties') ? json({ duties: [] }) : pending.promise),
		[{ kind: 'stems_job', id: 'one' }]
	);
	try {
		const signal = h.calls.find(({ path }) => path.endsWith('/jobs/one')).signal;
		h.setRefs([]);
		await settle();
		assert.equal(signal.aborted, true);
		pending.resolve(json(job('one', 'done')));
		await settle();
		assert.deepEqual(h.work.states, {});
		assert.equal(h.timers.size, 1, 'only the shared duty timer remains');
		h.setOpen(false);
		await settle();
		assert.equal(h.timers.size, 0);
		assert.ok(h.calls.every(({ signal }) => signal.aborted));
	} finally {
		h.close();
	}
});

test('a terminal press reconciliation wins over a later live background response', async () => {
	const pending = deferred();
	const ref = { kind: 'stems_job', id: 'one' };
	const h = await harness(
		(path) => (path.endsWith('/duties') ? json({ duties: [] }) : pending.promise),
		[ref]
	);
	try {
		h.work.reconcile(ref, job('one', 'done'));
		pending.resolve(json(job('one')));
		await settle();
		assert.equal(h.work.states['stems_job:one'].live, false);
	} finally {
		h.close();
	}
});

test('slow duty and job reads survive repeated timer ticks and eventually commit', async () => {
	const pendingDuties = deferred();
	const pendingJob = deferred();
	const h = await harness(
		(path) => {
			if (path.endsWith('/duties')) return pendingDuties.promise.then(json);
			return pendingJob.promise.then(json);
		},
		[
			{ kind: 'stems_job', id: 'one' },
			{ kind: 'duty', id: 'one' }
		]
	);
	try {
		const count = h.calls.length;
		const dutySignal = h.calls.filter(({ path }) => path.endsWith('/duties')).at(-1).signal;
		const jobSignal = h.calls.find(({ path }) => path.endsWith('/jobs/one')).signal;
		await h.tick();
		await h.tick();
		assert.equal(h.calls.length, count, 'busy targets skip timer ticks instead of restarting');
		assert.equal(dutySignal.aborted, false);
		assert.equal(jobSignal.aborted, false);
		pendingDuties.resolve({ duties: [duty('one')] });
		pendingJob.resolve(job('one', 'done'));
		await settle();
		assert.equal(h.work.states['stems_job:one'].live, false);
		assert.equal(h.work.states['duty:one'].live, true);
	} finally {
		h.close();
	}
});

test('an invalid successful live-list body is a visible read failure, never absence', async () => {
	let body = { duties: [duty('one')] };
	const h = await harness(() => json(body), [{ kind: 'duty', id: 'one' }]);
	try {
		body = {};
		await h.tick();
		assert.equal(h.work.states['duty:one'].live, true);
		assert.match(h.work.states['duty:one'].error, /invalid live duty list/);
	} finally {
		h.close();
	}
});

test('unrelated streamed frames do not restart requests for the same target IDs', async () => {
	const pending = deferred();
	const h = await harness(
		(path) => (path.endsWith('/duties') ? json({ duties: [] }) : pending.promise),
		[{ kind: 'stems_job', id: 'one' }]
	);
	try {
		const request = h.calls.find(({ path }) => path.endsWith('/jobs/one'));
		const count = h.calls.length;
		h.setRefs([
			{ kind: 'stems_job', id: 'one' },
			{ kind: 'stems_job', id: 'one' }
		]);
		await settle();
		assert.equal(request.signal.aborted, false);
		assert.equal(h.calls.length, count);
		pending.resolve(json(job('one')));
		await settle();
		assert.equal(h.work.states['stems_job:one'].live, true);
	} finally {
		h.close();
	}
});
