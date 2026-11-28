/**
 * B2BBOOTH-33: the shared booth's quality instruments on the app's own pages (S4 request,
 * private-path-redacted "Wiring the real booth" 2 and 3). Only when the page is opened
 * with `?booth_quality=1`; absent, nothing here runs beyond one URL read and nothing is loaded.
 *
 * The tap (`static/booth_tap.js`, a byte copy of `tests/b2b_e2e/booth_tap.js`, drift-tested) is a
 * plain script served as a static asset, never bundled: it patches `AudioNode.prototype.connect`,
 * so it must land BEFORE the audio graph is built, or the graph's connections are never tapped.
 * Loading it after a context exists fails loudly instead of measuring a partial graph.
 *
 * B2BBOOTH-108: a page that loaded the tap itself starts it and posts each increment of its
 * drain() to its own engine every 15 s, for one bounded 90 s capture per load
 * (`window.__odjBoothQualityPost.status()`); a tap a harness injected first is left to it.
 *
 * Lives outside `link/booth/` on purpose: the performance page wiring imports it statically, and
 * the booth modules stay behind the lazy-load boundary (B2BBOOTH-31).
 */

export const BOOTH_QUALITY_PARAM = 'booth_quality';
/** Where the static tap is served (apps/webui/frontend/static/booth_tap.js). */
export const BOOTH_TAP_SRC = '/booth_tap.js';

/** Strictly `booth_quality=1`, like `muted=1`: any other value leaves the page uninstrumented. */
export function boothQualityRequested(search: string): boolean {
	return new URLSearchParams(search).get(BOOTH_QUALITY_PARAM) === '1';
}

export interface BoothTapDocument {
	createElement(tag: 'script'): {
		src: string;
		async: boolean;
		onload: (() => void) | null;
		onerror: ((event: unknown) => void) | null;
	};
	head: { appendChild(node: unknown): unknown };
}

/** Load the tap as a classic script. Rejects, never loads, when an AudioContext already exists. */
export function loadBoothQualityTap(
	doc: BoothTapDocument,
	audioContexts: () => number
): Promise<void> {
	if (audioContexts() > 0) {
		return Promise.reject(
			new Error(
				`booth quality: an AudioContext already exists, so ${BOOTH_TAP_SRC} would tap a partial graph; open the page with ?${BOOTH_QUALITY_PARAM}=1 before any audio`
			)
		);
	}
	return new Promise((resolve, reject) => {
		const script = doc.createElement('script');
		script.src = BOOTH_TAP_SRC;
		script.async = false;
		script.onload = () => resolve();
		script.onerror = () => reject(new Error(`booth quality: ${BOOTH_TAP_SRC} failed to load`));
		doc.head.appendChild(script);
	});
}

// ---------------------------------------------------------------- the page drain (B2BBOOTH-108)
// On a real Mac no harness reads the tap, so the page that loaded it posts what it recorded to its
// own engine (`POST /api/v1/b2b/booth/quality`, S1c), where `scripts.booth_alignment_report real`
// GETs it back. A harness that injected the tap itself (the rig's init script) owns its drain, and
// the page leaves that tap alone.

export const BOOTH_QUALITY_POST_PATH = '/api/v1/b2b/booth/quality';
/** How often the page posts what it recorded since its last post. */
export const BOOTH_QUALITY_POST_MS = 15_000;
/** One capture per page load: the tap re-encodes everything since start() on every drain, so the
 * capture is bounded (about 23 MB of two 48 kHz taps; the engine's ring holds 48 MiB). Reload the
 * page with ?booth_quality=1 for another. */
export const BOOTH_QUALITY_CAPTURE_MS = 90_000;

export interface BoothTapDrainTap {
	label: string;
	sample_rate: number;
	state: string;
	chunks: unknown[];
	stamps: unknown[];
}

export interface BoothTapDrain {
	taps: BoothTapDrainTap[];
	inputs: unknown[];
	shown: unknown[];
	pings: unknown[];
}

/** The slice of `window.__odjBoothTap` the poster drives. */
export interface BoothTapHandle {
	start(): string[];
	stop(): void;
	drain(): BoothTapDrain;
}

/** How many records of each list were already posted. */
export interface BoothDrainSent {
	taps: Record<string, { chunks: number; stamps: number }>;
	inputs: number;
	shown: number;
}

export function emptyBoothDrainSent(): BoothDrainSent {
	return { taps: {}, inputs: 0, shown: 0 };
}

function _after<T>(list: T[], sent: number, what: string): T[] {
	if (list.length < sent)
		throw new Error(
			`booth quality: the tap's ${what} shrank from ${sent} to ${list.length} (someone restarted the tap under the page's capture)`
		);
	return list.slice(sent);
}

/** What a drain holds beyond what was posted (`drain()` repeats every record since `start()`; it
 * splices its pings itself, so those pass whole). Pure: returns the body and the new counts. */
export function boothDrainIncrement(
	drain: BoothTapDrain,
	sent: BoothDrainSent
): { body: BoothTapDrain; sent: BoothDrainSent } {
	const next: BoothDrainSent = { taps: {}, inputs: drain.inputs.length, shown: drain.shown.length };
	const taps = drain.taps.map((tap) => {
		const before = sent.taps[tap.label] ?? { chunks: 0, stamps: 0 };
		next.taps[tap.label] = { chunks: tap.chunks.length, stamps: tap.stamps.length };
		return {
			...tap,
			chunks: _after(tap.chunks, before.chunks, `${tap.label} chunks`),
			stamps: _after(tap.stamps, before.stamps, `${tap.label} stamps`)
		};
	});
	const body = {
		taps,
		inputs: _after(drain.inputs, sent.inputs, 'inputs'),
		shown: _after(drain.shown, sent.shown, 'shown'),
		pings: drain.pings
	};
	return { body, sent: next };
}

export interface BoothQualityPostStatus {
	state: 'capturing' | 'done' | 'failed';
	posts: number;
	bytes: number;
	last_error: string | null;
}

export interface BoothQualityPostDeps {
	/** POST one JSON body to this laptop's engine; rejects on anything but 2xx. */
	post(body: string): Promise<void>;
	/** Call `cb` every `ms`; returns the cancel. */
	every(ms: number, cb: () => void): () => void;
	nowMs(): number;
}

/** Start the tap and post its increments until the capture bound, then stop it and post the rest.
 * A failed post stops the capture and says so (`status().state === 'failed'`), never a silent gap. */
export function startBoothQualityPost(tap: BoothTapHandle, deps: BoothQualityPostDeps) {
	const status: BoothQualityPostStatus = {
		state: 'capturing',
		posts: 0,
		bytes: 0,
		last_error: null
	};
	let sent = emptyBoothDrainSent();
	let chain: Promise<void> = Promise.resolve();
	tap.start();
	const startedMs = deps.nowMs();
	const flush = async (): Promise<void> => {
		const next = boothDrainIncrement(tap.drain(), sent);
		const json = JSON.stringify(next.body);
		await deps.post(json);
		sent = next.sent;
		status.posts += 1;
		status.bytes += json.length;
	};
	const finish = (state: 'done' | 'failed', error: unknown = null): void => {
		cancel();
		if (state === 'failed') tap.stop();
		status.state = state;
		if (error !== null) {
			status.last_error = String(error);
			console.error(`[booth-quality] capture stopped: ${status.last_error}`);
		}
	};
	const tick = (): Promise<void> => {
		chain = chain.then(async () => {
			if (status.state !== 'capturing') return;
			const last = deps.nowMs() - startedMs >= BOOTH_QUALITY_CAPTURE_MS;
			try {
				if (last) tap.stop();
				await flush();
				if (last) finish('done');
			} catch (error) {
				finish('failed', error);
			}
		});
		return chain;
	};
	const cancel = deps.every(BOOTH_QUALITY_POST_MS, () => void tick());
	return { status: (): BoothQualityPostStatus => ({ ...status }), tick };
}

/** The page's own wiring: the tap it loaded, posted to its own engine. */
export function postBoothQualityToEngine(tap: BoothTapHandle, base: string) {
	return startBoothQualityPost(tap, {
		post: async (body) => {
			const response = await fetch(`${base}${BOOTH_QUALITY_POST_PATH}`, {
				method: 'POST',
				headers: { 'Content-Type': 'application/json' },
				body,
				cache: 'no-store'
			});
			if (!response.ok)
				throw new Error(
					`POST ${BOOTH_QUALITY_POST_PATH} answered ${response.status}: ${await response.text()}`
				);
		},
		every: (ms, cb) => {
			const id = setInterval(cb, ms);
			return () => clearInterval(id);
		},
		nowMs: () => performance.now()
	});
}
