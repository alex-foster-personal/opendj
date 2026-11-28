/**
 * B2BROOM-05: a timer that a hidden tab does not slow.
 *
 * A browser throttles a background tab's own `setInterval` to about one tick a minute. Found on
 * two real Macs (Tue 13 Oct 2026): Speakers off took about 80 s to reach a hidden tab, because
 * the Speakers switch is a once-a-second poll on the page's timer, while master mute (an order on
 * the long-poll command channel, woken by the network, not a timer) landed in about a second on
 * the same tab. A dedicated worker's timer keeps time in a hidden tab (the partner-audio loop has
 * been paced that way since B2BAUDIO-11, and its status reached the engine at under a second old
 * from that same hidden tab), so a job that must not wait runs from a worker's tick, and from the
 * page's timer only where there is no worker.
 *
 * `createTicker` is the pure half (the worker and the timers are handed in, so the unit suite
 * drives it); `startBackgroundTicker` is the browser's.
 */

export interface TickerWorker {
	onmessage: ((event: { data: unknown }) => void) | null;
	postMessage(message: { ms: number }): void;
	terminate(): void;
}

export interface TickerDeps {
	/** The worker that ticks (see `background-ticker.worker.ts`), or null where there is none. */
	makeWorker: () => TickerWorker | null;
	setInterval: (run: () => void, ms: number) => unknown;
	clearInterval: (id: unknown) => void;
}

export interface Ticker {
	/** Where the ticks come from: a worker's timer (not slowed in a hidden tab) or the page's. */
	home: 'worker' | 'page';
	stop(): void;
}

/** Run `run` every `ms`, paced by a worker when one can be made, else by the page's timer. */
export function createTicker(deps: TickerDeps, ms: number, run: () => void): Ticker {
	if (!(ms > 0)) throw new RangeError(`background ticker: the period must be positive, got ${ms}`);
	let worker: TickerWorker | null;
	try {
		worker = deps.makeWorker();
	} catch (error) {
		// Only "this page may not start a worker" (a content policy, a sandbox) falls back; anything else is a bug.
		if (!(error instanceof Error) || error.name !== 'SecurityError') throw error;
		worker = null;
	}
	if (worker === null) {
		const id = deps.setInterval(run, ms);
		let stopped = false;
		return {
			home: 'page',
			stop: () => {
				if (stopped) return;
				stopped = true;
				deps.clearInterval(id);
			}
		};
	}
	const ticking = worker;
	ticking.onmessage = () => run();
	ticking.postMessage({ ms });
	let stopped = false;
	return {
		home: 'worker',
		stop: () => {
			if (stopped) return;
			stopped = true;
			ticking.onmessage = null;
			ticking.terminate();
		}
	};
}

/** `createTicker` with this browser's worker and timers. */
export function startBackgroundTicker(ms: number, run: () => void): Ticker {
	return createTicker(
		{
			makeWorker: () =>
				typeof Worker === 'undefined'
					? null
					: (new Worker(new URL('./background-ticker.worker.ts', import.meta.url), {
							type: 'module'
						}) as unknown as TickerWorker),
			setInterval: (job, period) => setInterval(job, period),
			clearInterval: (id) => clearInterval(id as ReturnType<typeof setInterval>)
		},
		ms,
		run
	);
}
