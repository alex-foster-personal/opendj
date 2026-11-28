// A driven page clock for unit tests (issue #16954): node:test mock timers own setTimeout,
// setInterval and Date, and performance.now() reads the same mocked clock, so a test advances
// time by exact milliseconds instead of sleeping on a loaded runner and asserting a tolerance.
import { mock } from 'node:test';

const realSetImmediate = setImmediate;

/** Let promise chains (fetch replies, awaited engine calls) settle at the current instant. */
export async function flushAsync(rounds = 8) {
	for (let i = 0; i < rounds; i++) await new Promise((resolve) => realSetImmediate(resolve));
}

/**
 * Take over the clock, starting just ahead of the current performance.now(). Returns `advance(ms)`, which moves time
 * in `stepMs` slices, firing due timers at their own due instant and settling async work after
 * each slice, and `restore()`, which hands the real clock back.
 */
export function driveClock({ stepMs = 1 } = {}) {
	const realNow = performance.now;
	// Start on the next whole second (a step forward, never back), so sub-millisecond rounding in
	// the code under test lands the same way on every run.
	const perfBase = Math.ceil(realNow.call(performance) / 1000) * 1000 + 1000;
	const dateBase = Math.ceil(Date.now() / 1000) * 1000 + 1000;
	mock.timers.enable({ apis: ['setTimeout', 'setInterval', 'Date'], now: dateBase });
	performance.now = () => perfBase + (Date.now() - dateBase);
	return {
		async advance(ms) {
			await flushAsync();
			for (let left = ms; left > 0; left -= stepMs) {
				mock.timers.tick(Math.min(stepMs, left));
				await flushAsync();
			}
		},
		/** Settle `promise` while time stands still, advancing only if it waits on a timer. */
		async settle(promise, maxMs = 5000) {
			let done = false;
			const result = promise.finally(() => {
				done = true;
			});
			await flushAsync();
			for (let spent = 0; !done && spent < maxMs; spent += stepMs) {
				mock.timers.tick(stepMs);
				await flushAsync();
			}
			return result;
		},
		restore() {
			performance.now = realNow;
			mock.timers.reset();
		}
	};
}
