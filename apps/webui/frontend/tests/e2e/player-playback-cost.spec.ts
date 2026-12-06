// requirement: PLAYERMOD-16500
// [if] the same track plays in Gig (four decks), in Library during and after the grace, in Library preview alone and in Player [then] emit CPU, memory and audio render load per phase, plus the Gig to Library and Gig to Player handover gaps
// [if] Gig and Practice are opened idle and then with four decks loaded and one playing [then] emit the same per-phase load for each, so Practice's lighter profile is measured against Gig on one engine
// requirement: PERFMODE-17227
// [if] Practice loaded costs more than Gig loaded, starts a recording by itself, or idles 40 MB above Library [then] the capture fails
// requirement: PERFMODE-17229
// [if] on a fixture with stem bundles Practice loaded costs more than 50% of Gig loaded, or a Practice deck builds its stems before first use [then] the capture fails

import { test, type Browser, type CDPSession, type Page } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { writeFileSync } from 'node:fs';

const RESULT_PATH = process.env.PLAYER_COST_RESULT;
const API_BASE = process.env.PERFORMANCE_E2E_API_BASE ?? '';
const STABLE_IDS = (process.env.PLAYER_COST_STABLE_IDS ?? '').split(',').filter((s) => s !== '');
const SETTLE_MS = Number(process.env.PLAYER_COST_SETTLE_S ?? '8') * 1000;
const DWELL_MS = Number(process.env.PLAYER_COST_DWELL_S ?? '24') * 1000;
const TICK_MS = 3000;
/** `modes` measures only Library idle and the Gig and Practice phases (a fast loop for memory work). */
const SCOPE = process.env.PLAYER_COST_SCOPE ?? 'all';
if (SCOPE !== 'all' && SCOPE !== 'modes')
	throw new Error(`PLAYER_COST_SCOPE must be all or modes, got ${SCOPE}`);
const log = (msg: string) => console.log(`[cost ${new Date().toISOString()}] ${msg}`);

interface ProcessInfo {
	id: number;
	type: string;
	cpuTime: number;
}

interface PhaseResult {
	phase: string;
	/** CPU % (100 = one core) over the dwell, from cumulative cpu time deltas. */
	cpu_percent_by_type: Record<string, number>;
	cpu_percent_chromium: number;
	cpu_percent_engine: number;
	/** phys_footprint at the end of the dwell, MB. */
	footprint_mb_by_type: Record<string, number>;
	footprint_mb_chromium: number;
	footprint_mb_engine: number;
	/** The engine's child processes (a recording's encoder among them), MB. */
	footprint_mb_engine_children: number;
	/** Every live AudioContext: median render capacity (share of each render quantum spent rendering). */
	audio_contexts: { id: string; median_render_capacity: number; max_render_capacity: number }[];
	audio_render_capacity_total: number;
	idle_probe: unknown;
	/** Each loaded deck's stem status and playback (`original` = held neutral), when on /performance. */
	deck_stems: Record<string, { status: string; playback: string | null }> | null;
}

function _footprintMb(pid: number): number {
	const out = execFileSync('/usr/bin/footprint', ['-p', String(pid)], { encoding: 'utf-8' });
	const match = out.match(/Footprint:\s+([\d.]+)\s+(KB|MB|GB)/);
	if (match === null) throw new Error(`footprint gave no total for ${pid}`);
	const value = Number(match[1]);
	return match[2] === 'KB' ? value / 1024 : match[2] === 'GB' ? value * 1024 : value;
}

function _enginePid(): number {
	const port = new URL(API_BASE).port;
	const out = execFileSync('/usr/sbin/lsof', ['-nP', `-iTCP:${port}`, '-sTCP:LISTEN', '-t'], {
		encoding: 'utf-8'
	});
	const pid = Number(out.trim().split('\n')[0]);
	if (!Number.isInteger(pid) || pid <= 0) throw new Error(`no engine listening on ${port}`);
	return pid;
}

function _childPids(pid: number): number[] {
	try {
		const out = execFileSync('/usr/bin/pgrep', ['-P', String(pid)], { encoding: 'utf-8' });
		return out
			.trim()
			.split('\n')
			.filter((s) => s !== '')
			.map(Number);
	} catch {
		return []; // pgrep exits 1 when there are none
	}
}

function _alive(pid: number): boolean {
	try {
		process.kill(pid, 0);
		return true;
	} catch {
		return false;
	}
}

/** Footprint of every descendant of `pid`, MB. A short-lived child (a probe) that exits
 * between the listing and its read costs nothing; one still alive that cannot be read throws. */
function _descendantsFootprintMb(pid: number): number {
	let total = 0;
	for (const child of _childPids(pid)) {
		try {
			total += _footprintMb(child);
		} catch (error) {
			if (_alive(child)) throw error;
			continue;
		}
		total += _descendantsFootprintMb(child);
	}
	return total;
}

function _engineCpuSeconds(pid: number): number {
	const out = execFileSync('/bin/ps', ['-o', 'time=', '-p', String(pid)], { encoding: 'utf-8' });
	const parts = out.trim().split(':').map(Number);
	return parts.reduce((acc, part) => acc * 60 + part, 0);
}

async function _processInfo(cdp: CDPSession): Promise<ProcessInfo[]> {
	const res = (await cdp.send('SystemInfo.getProcessInfo')) as { processInfo: ProcessInfo[] };
	return res.processInfo;
}

function _median(values: number[]): number {
	if (values.length === 0) throw new Error('median of nothing');
	const sorted = [...values].sort((a, b) => a - b);
	const mid = Math.floor(sorted.length / 2);
	return sorted.length % 2 === 0 ? (sorted[mid - 1] + sorted[mid]) / 2 : sorted[mid];
}

class AudioWatch {
	readonly contexts = new Set<string>();
	constructor(readonly session: CDPSession) {}
	static async attach(page: Page): Promise<AudioWatch> {
		const session = await page.context().newCDPSession(page);
		const watch = new AudioWatch(session);
		session.on(
			'WebAudio.contextCreated',
			(e: { context: { contextId: string; contextType: string } }) => {
				if (e.context.contextType === 'realtime') watch.contexts.add(e.context.contextId);
			}
		);
		session.on(
			'WebAudio.contextChanged',
			(e: { context: { contextId: string; contextState: string } }) => {
				if (e.context.contextState === 'running') watch.contexts.add(e.context.contextId);
				else watch.contexts.delete(e.context.contextId);
			}
		);
		session.on('WebAudio.contextWillBeDestroyed', (e: { contextId: string }) => {
			watch.contexts.delete(e.contextId);
		});
		await session.send('WebAudio.enable');
		return watch;
	}
	async sample(): Promise<Map<string, number>> {
		const out = new Map<string, number>();
		for (const id of [...this.contexts]) {
			try {
				const res = (await this.session.send('WebAudio.getRealtimeData', { contextId: id })) as {
					realtimeData: { renderCapacity: number };
				};
				out.set(id, res.realtimeData.renderCapacity);
			} catch {
				this.contexts.delete(id);
			}
		}
		return out;
	}
}

async function measurePhase(
	phase: string,
	page: Page,
	cdp: CDPSession,
	audio: AudioWatch,
	dwellMs: number = DWELL_MS
): Promise<PhaseResult> {
	log(`measure ${phase}`);
	const enginePid = _enginePid();
	const startInfo = await _processInfo(cdp);
	const startEngine = _engineCpuSeconds(enginePid);
	const startAt = Date.now();
	const capacity = new Map<string, number[]>();
	while (Date.now() - startAt < dwellMs) {
		for (const [id, value] of await audio.sample()) {
			capacity.set(id, [...(capacity.get(id) ?? []), value]);
		}
		await page.waitForTimeout(TICK_MS);
	}
	const elapsedS = (Date.now() - startAt) / 1000;
	const endInfo = await _processInfo(cdp);
	const endEngine = _engineCpuSeconds(enginePid);
	const startById = new Map(startInfo.map((p) => [p.id, p.cpuTime]));
	const cpuByType: Record<string, number> = {};
	const footprintByType: Record<string, number> = {};
	for (const proc of endInfo) {
		const delta = proc.cpuTime - (startById.get(proc.id) ?? 0);
		cpuByType[proc.type] = (cpuByType[proc.type] ?? 0) + (100 * delta) / elapsedS;
		footprintByType[proc.type] = (footprintByType[proc.type] ?? 0) + _footprintMb(proc.id);
	}
	const contexts = [...capacity.entries()].map(([id, values]) => ({
		id,
		median_render_capacity: _median(values),
		max_render_capacity: Math.max(...values)
	}));
	const idleProbe = await page.evaluate(
		() => window.musicDjToolsLibraryMode?.read_idle_probe() ?? null
	);
	const deckStems = await page.evaluate(() => {
		const ipc = window.musicDjToolsPerformance;
		if (ipc === undefined) return null;
		const decks = ipc.query().decks;
		const out: Record<string, { status: string; playback: string | null }> = {};
		for (const d of [1, 2, 3, 4] as const) {
			const deck = decks[d];
			if (deck?.stable_id)
				out[d] = { status: deck.stems.status, playback: deck.stems.playback ?? null };
		}
		return out;
	});
	const sum = (rec: Record<string, number>) => Object.values(rec).reduce((a, b) => a + b, 0);
	return {
		phase,
		cpu_percent_by_type: cpuByType,
		cpu_percent_chromium: sum(cpuByType),
		cpu_percent_engine: (100 * (endEngine - startEngine)) / elapsedS,
		footprint_mb_by_type: footprintByType,
		footprint_mb_chromium: sum(footprintByType),
		footprint_mb_engine: _footprintMb(enginePid),
		footprint_mb_engine_children: _descendantsFootprintMb(enginePid),
		audio_contexts: contexts,
		audio_render_capacity_total: contexts.reduce((a, c) => a + c.median_render_capacity, 0),
		idle_probe: idleProbe,
		deck_stems: deckStems
	};
}

async function recorderStatus(page: Page): Promise<{ active: boolean; session_id: string | null }> {
	return page.evaluate(async () => {
		const res = await fetch('/api/sets/recorder');
		if (!res.ok) throw new Error(`recorder status ${res.status}`);
		return (await res.json()) as { active: boolean; session_id: string | null };
	});
}

/** Stop a recording this capture started. One it cannot stop (409: another
 *  page's, left behind) is reported, not fatal; `recorder_started` still tells
 *  a new session from it. */
async function stopRecording(page: Page): Promise<number | null> {
	const status = await recorderStatus(page);
	if (!status.active || status.session_id === null) return null;
	const code = await page.evaluate(async (id) => {
		const res = await fetch(`/api/sets/recorder/${id}/stop`, { method: 'POST' });
		return res.status;
	}, status.session_id);
	if (code === 409) return code;
	if (code >= 400) throw new Error(`recorder stop ${code}`);
	await page.waitForFunction(
		async () => !((await (await fetch('/api/sets/recorder')).json()) as { active: boolean }).active,
		undefined,
		{ timeout: 20_000, polling: 500 }
	);
	return code;
}

async function pickMode(page: Page, href: string): Promise<void> {
	const picker = page.locator('details.mode-picker');
	await picker.locator('summary[aria-label="Choose app mode"]').click();
	await picker.locator(`a.mode-card[data-testid="mode-card"][href="${href}"]`).click();
	// Leaving a playing Gig asks first (gig leave guard); keep the set playing,
	// which is the carry this capture measures.
	const keep = page.getByTestId('gig-leave-keep');
	await Promise.race([
		page.waitForURL((url) => url.pathname === href, { timeout: 30_000 }),
		keep.waitFor({ state: 'visible', timeout: 30_000 }).then(() => keep.click())
	]);
	await page.waitForURL((url) => url.pathname === href, { timeout: 30_000 });
}

async function gigWithFourDecksPlaying(page: Page, query: string): Promise<void> {
	await page.goto(`/performance?${query}`, { waitUntil: 'domcontentloaded' });
	await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
	log('gig ipc up');
	const ids = [0, 1, 2, 3].map((i) => STABLE_IDS[i % STABLE_IDS.length]);
	for (const [index, sid] of ids.entries()) {
		await page.evaluate(
			async ({ deck, sid }) => {
				await window.musicDjToolsPerformance!.dispatch({ type: 'load', deck, stable_id: sid });
			},
			{ deck: (index + 1) as 1 | 2 | 3 | 4, sid }
		);
	}
	await page.waitForFunction(
		() => {
			const decks = window.musicDjToolsPerformance!.query().decks;
			return ([1, 2, 3, 4] as const).every((d) => (decks[d]?.duration_ms ?? 0) > 0);
		},
		undefined,
		{ timeout: 120_000 }
	);
	log('four decks loaded');
	// A deck's stem bundle lands after the deck can play; measure once every
	// deck has settled (ready, held or none), not mid-decode.
	await page.waitForFunction(
		() => {
			const decks = window.musicDjToolsPerformance!.query().decks;
			return ([1, 2, 3, 4] as const).every((d) => decks[d]?.stems.status !== 'loading');
		},
		undefined,
		{ timeout: 300_000 }
	);
	await page.evaluate(async () => {
		await window.musicDjToolsPerformance!.dispatch({ type: 'seek', deck: 1, position_ms: 30_000 });
		await window.musicDjToolsPerformance!.dispatch({ type: 'play', deck: 1, playing: true });
	});
	await page.waitForFunction(
		() => window.musicDjToolsPerformance!.query().decks[1]?.playing === true
	);
}

async function freshPage(browser: Browser): Promise<{ page: Page; audio: AudioWatch }> {
	const context = await browser.newContext({ viewport: { width: 1280, height: 800 } });
	const page = await context.newPage();
	const audio = await AudioWatch.attach(page);
	return { page, audio };
}

/** Deck 1's position on a fresh published tick, so a stale snapshot does not skew the jump. */
async function freshGigTick(page: Page): Promise<{ position_ms: number; at: number }> {
	return page.evaluate(async () => {
		const read = () => window.musicDjToolsPerformance!.query().decks[1]!.position_ms as number;
		const last = read();
		const t0 = performance.now();
		while (performance.now() - t0 < 2000) {
			const p = read();
			if (p !== last) return { position_ms: p, at: performance.now() };
			await new Promise((r) => setTimeout(r, 1));
		}
		throw new Error('Gig deck 1 published no tick');
	});
}

/**
 * The jump of a handed-over track, read on a fresh 10 Hz tick a second after
 * the handover, so neither the first snapshot (stamped when the start is
 * scheduled, ahead of the audio) nor a stale tick skews it.
 */
async function measureJump(
	page: Page,
	before: { position_ms: number; at: number },
	read: 'library' | 'player'
): Promise<number> {
	const tick = await page.evaluate(async (which) => {
		const now = () =>
			which === 'library'
				? (window.musicDjToolsLibraryPreview?.query().position_ms ?? 0)
				: (window.musicDjToolsTrackify?.query().deck.position_ms ?? 0);
		await new Promise((r) => setTimeout(r, 1000));
		const last = now();
		const t0 = performance.now();
		while (performance.now() - t0 < 2000) {
			const p = now();
			if (p !== last) return { at: performance.now(), position_ms: p };
			await new Promise((r) => setTimeout(r, 1));
		}
		throw new Error('the handed-over track published no tick');
	}, read);
	return Math.round(tick.position_ms - (before.position_ms + (tick.at - before.at)));
}

test('playback cost per mode, same track', async ({ browser }) => {
	test.setTimeout(15 * 60_000);
	if (!RESULT_PATH) throw new Error('PLAYER_COST_RESULT is required');
	if (STABLE_IDS.length === 0) throw new Error('PLAYER_COST_STABLE_IDS is required');
	const cdp = await browser.newBrowserCDPSession();
	const phases: PhaseResult[] = [];
	const notes: Record<string, unknown> = {};
	// Written after every phase too, so a later step's failure keeps what was measured.
	const flush = () => writeFileSync(RESULT_PATH, JSON.stringify({ phases, notes }, null, 2));
	const push = phases.push.bind(phases);
	phases.push = (...rows: PhaseResult[]) => {
		const n = push(...rows);
		flush();
		return n;
	};

	log('0. Idle');
	// 0. Idle Library, nothing playing: the floor.
	{
		const { page, audio } = await freshPage(browser);
		await page.goto('/performance', { waitUntil: 'domcontentloaded' });
		await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
		await pickMode(page, '/');
		await page.waitForFunction(() => window.musicDjToolsLibraryPreview?.version === 1);
		await page.waitForTimeout(SETTLE_MS);
		phases.push(await measurePhase('library_idle', page, cdp, audio));
		// 1. Library preview alone (never entered Gig): the light player today.
		if (SCOPE === 'all') {
			await page.evaluate(async (sid) => {
				await window.musicDjToolsLibraryPreview!.play(sid, 0.1);
			}, STABLE_IDS[0]);
			await page.waitForFunction(
				() => window.musicDjToolsLibraryPreview!.query().status === 'playing'
			);
			await page.waitForTimeout(SETTLE_MS);
			phases.push(await measurePhase('library_preview_only', page, cdp, audio));
		}
		await page.context().close();
	}

	log('1b. Gig and Practice, idle then loaded');
	{
		// Start 1b with no recording running (an earlier phase's first play may have started one).
		const { page } = await freshPage(browser);
		await page.goto('/performance?muted=1', { waitUntil: 'domcontentloaded' });
		notes.recorder_before_1b = { ...(await recorderStatus(page)), stop: await stopRecording(page) };
		await page.context().close();
	}
	// 1b. The same surface in both configs: idle (nothing loaded), then four
	// decks loaded and one playing. Practice should cost less than Gig.
	for (const [label, query] of [
		['gig', ''],
		['practice', 'context=practice']
	] as const) {
		const { page, audio } = await freshPage(browser);
		await page.goto(`/performance?${query}`, { waitUntil: 'domcontentloaded' });
		await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
		// Choose the mode from its own menu card, as a person does, so the mode's
		// own settings (its resource posture) apply; a bare URL keeps the last ones.
		const href = query === '' ? '/performance' : `/performance?${query}`;
		const picker = page.locator('details.mode-picker');
		await picker.locator('summary[aria-label="Choose app mode"]').click();
		await picker.locator(`a.mode-card[data-testid="mode-card"][href="${href}"]`).click();
		await page.waitForFunction(() => window.musicDjToolsPerformance?.version === 1);
		notes[`${label}_posture`] = await page.evaluate(async () => {
			const res = await fetch('/api/v1/app-posture');
			return res.ok ? (((await res.json()) as { posture?: string }).posture ?? null) : null;
		});
		await page.waitForTimeout(SETTLE_MS);
		phases.push(await measurePhase(`${label}_idle`, page, cdp, audio));
		const recBefore = await recorderStatus(page);
		await gigWithFourDecksPlaying(page, query);
		await page.waitForTimeout(SETTLE_MS);
		phases.push(await measurePhase(`${label}_four_decks_one_playing`, page, cdp, audio));
		// Whether this label's first play started a recording (a new session, or
		// one where none ran); then stopped, so it does not load later phases.
		const recAfter = await recorderStatus(page);
		notes[`${label}_recorder_started`] =
			recAfter.active && (!recBefore.active || recAfter.session_id !== recBefore.session_id);
		notes[`${label}_recorder_stop`] = await stopRecording(page);
		await page.context().close();
	}

	if (SCOPE === 'modes') {
		flush();
		assertPracticeProfile(phases, notes);
		return;
	}

	log('1c. Player alone');
	// 1c. Player opened directly, one track playing: the Player card's cost on
	// its own, whatever the Gig to Player handover below does.
	{
		const { page, audio } = await freshPage(browser);
		await page.goto('/music-player', { waitUntil: 'domcontentloaded' });
		await page.waitForFunction(() => window.musicDjToolsTrackify !== undefined);
		await page.evaluate(() => window.musicDjToolsTrackify!.select_playlist('all'));
		await page.waitForFunction(
			(sid) => {
				try {
					window.musicDjToolsTrackify!.play_track(sid);
					return true;
				} catch {
					return false; // the All Tracks feed is still loading
				}
			},
			STABLE_IDS[0],
			{ timeout: 30_000, polling: 500 }
		);
		await page.waitForFunction(
			() => window.musicDjToolsTrackify!.query().deck.playing === true,
			undefined,
			{ timeout: 60_000 }
		);
		await page.waitForTimeout(SETTLE_MS);
		phases.push(await measurePhase('player_only', page, cdp, audio));
		await page.context().close();
	}

	log('2..4.');
	// 2..4. Gig, then Library with the default 30 s grace. A failed handover is
	// noted and the capture goes on, so Player is still measured.
	const libraryRun = await freshPage(browser);
	try {
		const { page, audio } = libraryRun;
		await gigWithFourDecksPlaying(page, '');
		await page.waitForTimeout(SETTLE_MS);
		phases.push(await measurePhase('gig_four_decks_one_playing', page, cdp, audio));
		const before = await freshGigTick(page);
		await pickMode(page, '/');
		const handover = await page.evaluate(async () => {
			const t0 = performance.now();
			while (performance.now() - t0 < 10_000) {
				const snap = window.musicDjToolsLibraryPreview?.query();
				if (snap?.status === 'playing')
					return { at: performance.now(), position_ms: snap.position_ms };
				await new Promise((r) => setTimeout(r, 5));
			}
			throw new Error('carried track never started in Library');
		});
		const expectedMs = before.position_ms + (handover.at - before.at);
		notes.handover = {
			click_to_preview_playing_ms: Math.round(handover.at - before.at),
			first_snapshot_jump_ms: Math.round(handover.position_ms - expectedMs),
			position_jump_ms: await measureJump(page, before, 'library')
		};
		phases.push(await measurePhase('library_in_grace', page, cdp, audio, 18_000));
		notes.light_handover = await page.evaluate(
			() => window.musicDjToolsLightHandover?.read_last() ?? null
		);
		await page.waitForFunction(
			() => {
				const hold = window.musicDjToolsLibraryMode?.read_idle_probe().gig_hold;
				return hold !== undefined && hold.state === 'released';
			},
			undefined,
			{ timeout: 60_000 }
		);
		await page.waitForTimeout(SETTLE_MS);
		phases.push(await measurePhase('library_after_grace', page, cdp, audio));
	} catch (error) {
		notes.library_handover_error = String(error);
		log(`library handover failed: ${String(error)}`);
	} finally {
		await libraryRun.page.context().close();
	}

	log('5. Gig');
	// 5. Gig, then Player (PERFMODE-16543: the carry continues on the light player).
	const playerRun = await freshPage(browser);
	try {
		const { page, audio } = playerRun;
		await gigWithFourDecksPlaying(page, '');
		const before = await freshGigTick(page);
		await pickMode(page, '/music-player');
		const handover = await page.evaluate(async () => {
			const t0 = performance.now();
			while (performance.now() - t0 < 10_000) {
				const deck = window.musicDjToolsTrackify?.query().deck;
				if (deck?.playing === true && (deck.position_ms ?? 0) > 0)
					return { at: performance.now(), position_ms: deck.position_ms as number };
				await new Promise((r) => setTimeout(r, 5));
			}
			throw new Error('carried track never started in Player');
		});
		const expectedMs = before.position_ms + (handover.at - before.at);
		notes.player_handover = {
			click_to_player_playing_ms: Math.round(handover.at - before.at),
			first_snapshot_jump_ms: Math.round(handover.position_ms - expectedMs),
			position_jump_ms: await measureJump(page, before, 'player')
		};
		await page.waitForTimeout(SETTLE_MS);
		notes.player_light_handover = await page.evaluate(
			() => window.musicDjToolsLightHandover?.read_last() ?? null
		);
		notes.player_deck_state = await page.evaluate(() => ({
			performance_session: window.musicDjToolsPerformance !== undefined,
			deck: window.musicDjToolsTrackify?.query().deck ?? null
		}));
		phases.push(await measurePhase('player_view', page, cdp, audio));
	} catch (error) {
		notes.player_handover_error = String(error);
		log(`player handover failed: ${String(error)}`);
	} finally {
		await playerRun.page.context().close();
	}

	flush();
	assertPracticeProfile(phases, notes);
});

/** PERFMODE-17229: with stem bundles on the decks, Practice loaded costs at most this share of Gig loaded. */
const PRACTICE_STEMS_MAX_SHARE_OF_GIG = 0.5;

/**
 * PERFMODE-17227, the Practice memory profile: on this fixture Practice costs
 * no more than Gig with the same decks loaded, starts no recording by itself,
 * and opens at Library's idle cost. PERFMODE-17229: on a fixture whose tracks
 * have stem bundles, Practice keeps them waiting for first use (every deck
 * reads them ready on the original file) and costs at most
 * PRACTICE_STEMS_MAX_SHARE_OF_GIG of Gig. Checked after the result is written,
 * so a failing capture still leaves its numbers.
 */
function assertPracticeProfile(phases: PhaseResult[], notes: Record<string, unknown>): void {
	const row = (name: string): PhaseResult => {
		const found = phases.find((p) => p.phase === name);
		if (found === undefined) throw new Error(`the capture has no ${name} phase`);
		return found;
	};
	const total = (name: string): number => {
		const found = row(name);
		return (
			found.footprint_mb_chromium + found.footprint_mb_engine + found.footprint_mb_engine_children
		);
	};
	const practice = total('practice_four_decks_one_playing');
	const gig = total('gig_four_decks_one_playing');
	const gigStems = Object.values(row('gig_four_decks_one_playing').deck_stems ?? {});
	const withStems = gigStems.length > 0 && gigStems.every((d) => d.status === 'ready');
	if (withStems) {
		const waiting = Object.values(row('practice_four_decks_one_playing').deck_stems ?? {});
		if (
			waiting.length !== 4 ||
			!waiting.every((d) => d.status === 'ready' && d.playback === 'original')
		) {
			throw new Error(
				`Practice decks must read stems ready on the original file: ${JSON.stringify(waiting)}`
			);
		}
		if (practice > gig * PRACTICE_STEMS_MAX_SHARE_OF_GIG) {
			throw new Error(
				`Practice loaded ${practice.toFixed(0)} MB is above ${PRACTICE_STEMS_MAX_SHARE_OF_GIG * 100}% of Gig's ${gig.toFixed(0)} MB (stems fixture)`
			);
		}
	} else if (practice > gig * 1.02) {
		throw new Error(
			`Practice loaded ${practice.toFixed(0)} MB is above Gig's ${gig.toFixed(0)} MB`
		);
	}
	if (notes.practice_recorder_started !== false) {
		throw new Error('a first play in Practice started a set recording');
	}
	const idleGap = total('practice_idle') - total('library_idle');
	if (idleGap > 40) {
		throw new Error(`Practice idle is ${idleGap.toFixed(0)} MB above Library idle (limit 40 MB)`);
	}
}
