// requirement: AutoDJ never-silent (PR 16236)
/**
 * Auto DJ keeps the music going when a planned transition fails, measured at the page's real audio output.
 *
 * Real engine, real decoded fixture audio (playlist e2e-fixture-autoplay-chain, three 60 s tracks), real AudioContext.
 * Only the engine's three transition answers are doubles, and they are faults: odd transitions get decide 422
 * no_analysis, even transitions get an echo_out plan carrying fx_echo, which the page's plan runner refuses with
 * fx_unavailable. Either way the early decision goes to `fallback` and the end-of-track handoff must play the next track.
 * Silence is read from an AnalyserNode on every AudioContext.destination (support/destination-audio-tap.ts), never from
 * state flags.
 *
 * [if] transitions 1 and 2 both fail as above [then] the longest output silence from track 1 audible until track 3 is
 *   audible is under 1.0 s, and track 3 becomes audible [else stop: Auto DJ let the music stop].
 * [if] 20 faulted transitions run as 10 fresh chain runs of two (AUTODJ_NEVER_SILENT_LOOP=20, Test B) [then] no transition leaves the
 *   output below the floor for more than 5 s (a halt) [else stop: halts are counted and the test fails].
 */
import { expect, test, type Page } from '@playwright/test';

import { API_BASE, dispatch, query, waitAudible, waitForIpc } from './support/beat-sync-e2e';
import { DESTINATION_RMS_FLOOR, installDestinationTap } from './support/destination-audio-tap';

const PLAYLIST_ID = 'e2e-fixture-autoplay-chain';
const SEEK_BEFORE_END_MS = 25_000;
const HALT_MS = 5_000;
const LOOP_TRANSITIONS = Number(process.env.AUTODJ_NEVER_SILENT_LOOP ?? '0');

type Win = Window & {
	__destTaps?: AnalyserNode[];
	__silence?: { t: number; rms: number }[];
};

//----- output sampler

async function startOutputSampler(page: Page, floor: number): Promise<void> {
	await page.evaluate((f) => {
		const w = window as Win;
		w.__silence = [];
		const buf = new Float32Array(2048);
		setInterval(() => {
			let rms = 0;
			for (const tap of w.__destTaps ?? []) {
				tap.getFloatTimeDomainData(buf);
				let sum = 0;
				for (const v of buf) sum += v * v;
				rms = Math.max(rms, Math.sqrt(sum / buf.length));
			}
			w.__silence!.push({ t: performance.now(), rms });
			void f;
		}, 50);
	}, floor);
}

interface SilenceStats {
	longestS: number;
	currentS: number;
	runsOverHaltS: number[];
	audibleSeen: boolean;
}

async function readSilence(page: Page): Promise<SilenceStats> {
	return page.evaluate(
		({ floor, haltMs }) => {
			const samples = (window as Win).__silence ?? [];
			const first = samples.findIndex((s) => s.rms >= floor);
			if (first < 0) return { longestS: 0, currentS: 0, runsOverHaltS: [], audibleSeen: false };
			let longest = 0;
			let runStart: number | null = null;
			const runs: number[] = [];
			let last = samples[first].t;
			for (const s of samples.slice(first)) {
				last = s.t;
				if (s.rms < floor) {
					if (runStart === null) runStart = s.t;
				} else if (runStart !== null) {
					const len = s.t - runStart;
					longest = Math.max(longest, len);
					if (len > haltMs) runs.push(len / 1000);
					runStart = null;
				}
			}
			const current = runStart === null ? 0 : last - runStart;
			longest = Math.max(longest, current);
			return {
				longestS: longest / 1000,
				currentS: current / 1000,
				runsOverHaltS: runs,
				audibleSeen: true
			};
		},
		{ floor: DESTINATION_RMS_FLOOR, haltMs: HALT_MS }
	);
}

//----- faults

interface Master {
	deck: 1 | 2 | 3 | 4;
	stable_id: string;
	duration_ms: number | null;
}

async function currentMaster(page: Page): Promise<Master | null> {
	const state = await query(page);
	for (const deck of [1, 2, 3, 4] as const) {
		const d = state.decks[deck];
		if (d.is_master && d.playing && d.stable_id !== null)
			return { deck, stable_id: d.stable_id, duration_ms: d.duration_ms };
	}
	return null;
}

/** transition() returns the 1-based number of the transition now being planned. */
async function installFaults(page: Page, transition: () => number): Promise<void> {
	page.on('console', (m) => {
		const t = m.text();
		if (/fx_unavailable|fallback/i.test(t)) log(`page: ${t.slice(0, 200)}`);
	});
	await page.route('**/api/v1/dj/transition/decide', async (route) => {
		const body = route.request().postDataJSON() as { shortlist?: string[]; track?: string };
		const n = transition();
		log(`decide for transition ${n}: ${n % 2 === 1 ? '422 no_analysis' : 'echo_out window'}`);
		if (n % 2 === 1) {
			await route.fulfill({
				status: 422,
				json: {
					error: 'no_analysis',
					message: `track ${body.track ?? 'x'} has no usable analysis here: anlz energy segments cover none`
				}
			});
			return;
		}
		const incoming = body.shortlist?.[0] ?? '';
		const window_ = {
			start_bar: 2,
			start_ms: 40_000,
			max_bars: 8,
			label: 'outro',
			energy: 0.4,
			vocal_free_bars: 8,
			score: 0.7,
			reason: 'e2e'
		};
		await route.fulfill({
			json: {
				track: incoming,
				window: window_,
				style: 'echo_out',
				bars: 8,
				reason: 'echo_out over 8 bars (e2e fault)',
				windows: [window_],
				rejected: [],
				out_bar_now: 1,
				m_measured: false
			}
		});
	});
	await page.route('**/api/v1/dj/transition/prepare', async (route) => {
		const body = route.request().postDataJSON() as { in_track?: string; incoming?: string };
		await route.fulfill({
			json: {
				state: 'ready',
				candidates: 3,
				reason: '',
				render_ms: 1,
				in_track: body.in_track ?? body.incoming ?? ''
			}
		});
	});
	await page.route('**/api/v1/dj/transition/plan', async (route) => {
		log(`plan for transition ${transition()}: echo_out with fx_echo`);
		const master = await currentMaster(page);
		const state = await query(page);
		const outDeck = master?.deck ?? 1;
		const inDeck = outDeck === 1 ? 2 : 1;
		const plan = {
			id: `plan-never-silent-${transition()}`,
			clock: { deck: outDeck, stable_id: master?.stable_id ?? '' },
			incoming: { deck: inDeck, stable_id: state.decks[inDeck].stable_id ?? '' },
			start_bar: 2,
			bars: 8,
			style: 'echo_out',
			prepare: [],
			events: [
				{ at_bar: 4, command: { type: 'fx_echo', deck: outDeck, value: 0.5 } },
				{ at_bar: 8, command: { type: 'fader', deck: outDeck, value: 0 } }
			],
			notes: []
		};
		await route.fulfill({
			json: {
				order: { plan },
				reason: 'echo_out (e2e fault)',
				intent: 'smooth',
				pick: {
					candidate: 'c1',
					style: 'echo_out',
					bars: 8,
					score: 0.4,
					out_start_bar: 2,
					rationale: 'e2e'
				},
				out_bar_now: 1,
				considered: 1,
				rendered: 1,
				propose_ms: 1,
				render_ms: 1,
				scored: true,
				plan_ms: 1,
				saved: false,
				plan: null
			}
		});
	});
}

//----- driver

async function chainTracks(page: Page): Promise<string[]> {
	const listing = await page.request.get(
		`${API_BASE}/api/v1/playlists/${PLAYLIST_ID}/tracks?limit=50`
	);
	expect(listing.ok(), 'autoplay-chain playlist').toBeTruthy();
	const ids = ((await listing.json()) as { tracks: { stable_id: string }[] }).tracks.map(
		(t) => t.stable_id
	);
	expect(ids.length, 'the chain playlist holds three tracks').toBeGreaterThanOrEqual(3);
	return ids;
}

async function seekNearEnd(page: Page, master: Master): Promise<void> {
	expect(master.duration_ms, 'master duration known').not.toBeNull();
	await dispatch(page, {
		type: 'seek',
		deck: master.deck,
		position_ms: Math.max(0, master.duration_ms! - SEEK_BEFORE_END_MS)
	});
}

async function startChain(page: Page, first: string): Promise<void> {
	await page.setViewportSize({ width: 1280, height: 800 });
	await page.goto(`/performance?playlist=${PLAYLIST_ID}`);
	await waitForIpc(page);
	await dispatch(page, { type: 'master_volume', value: 0.5 });
	await dispatch(page, { type: 'autoplay', enabled: false, by_user: true });
	for (const deck of [1, 2, 3, 4] as const) {
		const d = (await query(page)).decks[deck];
		if (d.playing) await dispatch(page, { type: 'play', deck, playing: false });
		if (d.stable_id !== null) await dispatch(page, { type: 'unload', deck });
	}
	await startOutputSampler(page, DESTINATION_RMS_FLOOR);
	await dispatch(page, { type: 'load', deck: 1, stable_id: first });
	await expect
		.poll(async () => (await query(page)).decks[1].duration_ms, { message: 'deck 1 loaded' })
		.not.toBeNull();
	await dispatch(page, { type: 'master', deck: 1 });
	// Each chain starts neutral: a pitch or Beat Sync left by the last chain narrows AutoPlay's BPM range.
	await dispatch(page, { type: 'beat_sync', deck: 1, enabled: false });
	await dispatch(page, { type: 'tempo', deck: 1, ratio: 1 });
	await dispatch(page, { type: 'play', deck: 1, playing: true });
	// Setup only: wait for the deck to report audible, then require it at the output.
	await waitAudible(page, 1);
	await expect
		.poll(async () => (await readSilence(page)).audibleSeen, {
			message: 'track 1 audible at the output',
			timeout: 30_000
		})
		.toBe(true);
	await seekNearEnd(page, (await currentMaster(page))!);
	await dispatch(page, { type: 'autoplay', enabled: true, by_user: true });
}

function log(line: string): void {
	console.log(`[never-silent] ${line}`);
}

//----- one chain run

interface ChainRun {
	transitions: number;
	masters: string[];
	lastAudible: boolean;
	longestS: number;
	halted: boolean;
	/** AutoPlay said its feed was played out: a stop the faults did not cause, so it is not counted as a halt. */
	exhausted: boolean;
}

const EXHAUSTED_LINE = /no unplayed playlist track/;

/** One chain run: track 1, then two faulted transitions. A halt is output below the floor for more than 5 s. */
async function runChainOnce(
	page: Page,
	ids: string[],
	counter: { transitions: number }
): Promise<ChainRun> {
	counter.transitions = 0;
	let exhausted = false;
	const onConsole = (m: { text(): string }): void => {
		if (EXHAUSTED_LINE.test(m.text())) exhausted = true;
	};
	page.on('console', onConsole);
	await startChain(page, ids[0]);
	let last = ids[0];
	const masters: string[] = [ids[0]];
	const deadline = Date.now() + 150_000;
	let lastAudible = false;
	let halted = false;
	while (Date.now() < deadline) {
		await page.waitForTimeout(500);
		const master = await currentMaster(page);
		if (master !== null && master.stable_id !== last) {
			counter.transitions += 1;
			last = master.stable_id;
			masters.push(last);
			log(`transition ${counter.transitions}: master deck ${master.deck} ${last.slice(0, 12)}`);
			if (counter.transitions < 2) await seekNearEnd(page, master);
		}
		if (counter.transitions >= 2) {
			await page.waitForTimeout(3_000);
			lastAudible = (await readSilence(page)).currentS === 0;
			break;
		}
		if ((await readSilence(page)).currentS * 1000 > HALT_MS) {
			halted = true;
			await page.waitForTimeout(5_000);
			const silentFor = (await readSilence(page)).currentS;
			log(`HALT after transition ${counter.transitions}: output silent ${silentFor.toFixed(1)} s`);
			break;
		}
	}
	const stats = await readSilence(page);
	page.off('console', onConsole);
	return {
		transitions: counter.transitions,
		masters,
		lastAudible,
		longestS: stats.longestS,
		halted,
		exhausted
	};
}

async function openChain(page: Page): Promise<{ ids: string[]; counter: { transitions: number } }> {
	await installDestinationTap(page);
	const counter = { transitions: 0 };
	await installFaults(page, () => counter.transitions + 1);
	await page.goto('/performance');
	await waitForIpc(page);
	return { ids: await chainTracks(page), counter };
}

//----- tests

test.setTimeout(300_000);

test('Test A: two failed plans in a row, the music never stops and track 3 plays', async ({
	page
}) => {
	const { ids, counter } = await openChain(page);
	const run = await runChainOnce(page, ids, counter);
	log(
		`masters ${run.masters.map((m) => m.slice(0, 12)).join(' > ')}; playlist third ${ids[2].slice(0, 12)}`
	);
	log(
		`TEST_A longest_silence_s=${run.longestS.toFixed(2)} transitions=${run.transitions} third_audible=${run.lastAudible} halted=${run.halted}`
	);
	expect(run.transitions, 'Auto DJ reached a third track').toBeGreaterThanOrEqual(2);
	expect(run.lastAudible, 'the third track is audible at the output').toBe(true);
	expect(run.longestS, 'longest output silence (s)').toBeLessThan(1.0);
});

test('Test B: N faulted transitions (N/2 chain runs of two), count halts', async ({ page }) => {
	test.skip(LOOP_TRANSITIONS <= 0, 'set AUTODJ_NEVER_SILENT_LOOP=20 to run the count');
	test.setTimeout((LOOP_TRANSITIONS / 2) * 160_000 + 60_000);
	const { ids, counter } = await openChain(page);
	let due = 0;
	let done = 0;
	let halts = 0;
	let longest = 0;
	let exhaustedAt = 0;
	for (let cycle = 1; cycle * 2 <= LOOP_TRANSITIONS; cycle += 1) {
		const run = await runChainOnce(page, ids, counter);
		if (run.halted && run.exhausted) {
			log(
				`cycle ${cycle}: AutoPlay feed exhausted (no unplayed track), stopping the count; not a halt`
			);
			exhaustedAt = cycle;
			break;
		}
		due += run.halted ? run.transitions + 1 : 2;
		done += run.transitions;
		if (run.halted) halts += 1;
		longest = Math.max(longest, run.longestS);
		log(
			`cycle ${cycle}: transitions=${run.transitions} halted=${run.halted} longest_s=${run.longestS.toFixed(2)}`
		);
	}
	log(
		`TEST_B transitions_due=${due} transitions_done=${done} halts=${halts} longest_silence_s=${longest.toFixed(2)} exhausted_at_cycle=${exhaustedAt}`
	);
	expect(halts, 'halts').toBe(0);
});
