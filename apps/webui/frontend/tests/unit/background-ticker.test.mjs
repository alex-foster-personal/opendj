// requirement: B2BROOM-05
// [if] a paced job runs on the page's own timer while a worker is available [then ⛔️] a hidden tab slows it to about once a minute (Speakers off took 80 s on a real Mac)
// [if] a browser with no worker gets no timer at all [then ⛔️] the job never runs
// [if] a stopped ticker keeps ticking, or keeps its worker [then ⛔️] a closed page polls for ever
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let mod;
before(async () => {
	mod = await loadTypeScriptModule('src/lib/rb/background-ticker.ts');
});

function fakeWorker() {
	return {
		posted: [],
		onmessage: null,
		terminated: false,
		postMessage(m) {
			this.posted.push(m);
		},
		terminate() {
			this.terminated = true;
		}
	};
}

function pageTimers() {
	const timers = { set: [], cleared: [] };
	timers.setInterval = (run, ms) => {
		timers.set.push({ run, ms });
		return timers.set.length;
	};
	timers.clearInterval = (id) => timers.cleared.push(id);
	return timers;
}

test('with a worker, the worker paces the job and the page timer is never used', () => {
	const worker = fakeWorker();
	const timers = pageTimers();
	let runs = 0;
	const ticker = mod.createTicker({ makeWorker: () => worker, ...timers }, 1000, () => {
		runs += 1;
	});
	assert.equal(ticker.home, 'worker');
	assert.deepEqual(
		worker.posted,
		[{ ms: 1000 }],
		'if the worker is not told the period then broken'
	);
	assert.deepEqual(
		timers.set,
		[],
		'if the page timer is used while a worker is available then broken (a hidden tab slows it)'
	);
	worker.onmessage({ data: 'tick' });
	worker.onmessage({ data: 'tick' });
	assert.equal(runs, 2);
	ticker.stop();
	assert.equal(worker.terminated, true, 'if a stopped ticker keeps its worker then broken');
	assert.equal(worker.onmessage, null);
	ticker.stop();
});

test('with no worker, the page timer paces the job, and stop clears it', () => {
	const timers = pageTimers();
	let runs = 0;
	const ticker = mod.createTicker({ makeWorker: () => null, ...timers }, 250, () => {
		runs += 1;
	});
	assert.equal(ticker.home, 'page');
	assert.equal(timers.set.length, 1, 'if a browser with no worker gets no timer then broken');
	assert.equal(timers.set[0].ms, 250);
	timers.set[0].run();
	assert.equal(runs, 1);
	ticker.stop();
	assert.deepEqual(timers.cleared, [1]);
});

test('a worker that cannot be made falls back to the page timer, any other failure is not swallowed', () => {
	const timers = pageTimers();
	const blocked = Object.assign(new Error('blocked by policy'), { name: 'SecurityError' });
	const ticker = mod.createTicker(
		{
			makeWorker: () => {
				throw blocked;
			},
			...timers
		},
		500,
		() => {}
	);
	assert.equal(ticker.home, 'page');
	assert.throws(
		() =>
			mod.createTicker(
				{
					makeWorker: () => {
						throw new TypeError('a bug');
					},
					...timers
				},
				500,
				() => {}
			),
		/a bug/
	);
	assert.throws(
		() => mod.createTicker({ makeWorker: () => null, ...timers }, 0, () => {}),
		/period/
	);
});
