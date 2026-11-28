// requirement: OJ-16279
/**
 * #16337: real /performance, folder ingest, audio and registered OJ tool.
 * [if] a saved Set starts beside a playing master [then] its deck takes master, [else stop].
 * [if] the Set approaches its end [then] Auto DJ plays its second entry, [else stop].
 * [if] that handoff completes [then] the original track still plays, [else stop].
 * Run with the performance config and an isolated MDT_DATA_DIR; canonical
 * fixture bytes are verified before copying and again after playback.
 */
import { expect, test, type Response } from '@playwright/test';
import { execFile } from 'node:child_process';
import { createHash } from 'node:crypto';
import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

import { API_BASE, dispatchPerformance, queryPerformance } from './support/deck-driver';
import { waitForPerformanceIpc } from './support/performance-ready';
import { assertRealPreMasterAnalyserOutput } from './support/preload1-e2e-helpers';
import {
	DESTINATION_RMS_FLOOR,
	installDestinationTap,
	sampleDestinationRms
} from './support/destination-audio-tap';

const ROOT = fileURLToPath(new URL('../../../../..', import.meta.url));
const FIXTURE_ROOT = join(ROOT, 'tests/fixtures/app-acceptance');
const runFile = promisify(execFile);
const RUN_SET_PLAY = `
import asyncio, json, sys
from apps.engine_core.assistant.api import ALL_TOOLS
from apps.engine_core.assistant.agent_contract import ToolContext
ctx = ToolContext(base_url=sys.argv[1], audible=True, audible_decks=frozenset({1}))
tool = next(tool for tool in ALL_TOOLS if tool.name == "set_play")
result = asyncio.run(tool.run(ctx, json.loads(sys.argv[2])))
print(json.dumps(result))
`;

interface FixtureTrack {
	file: string;
	title: string;
	sha256: string;
}

interface MirrorDeck {
	stable_id: string | null;
	playing: boolean;
	audible: boolean;
	transport_pending: boolean;
	is_master: boolean;
	duration_ms: number;
	position: { ms: number };
}

interface Mirror {
	mirror_stale: boolean;
	master_deck: number;
	decks: Record<string, MirrorDeck>;
}

test('saved Set takes presented master and advances beside the original master', async ({
	page,
	request
}, testInfo) => {
	if (process.env.PERFORMANCE_E2E_START_SERVERS === '0') {
		throw new Error('Set acceptance requires the performance harness to own its isolated backend');
	}
	const manifestBytes = readFileSync(join(FIXTURE_ROOT, 'fixture.json'));
	const manifest = JSON.parse(manifestBytes.toString('utf8')) as {
		schema: string;
		tracks: FixtureTrack[];
	};
	expect(manifest.schema).toBe('opendj-acceptance-fixture/v1');
	const titles = ['Acceptance Kick 124', 'Acceptance Pulse', 'Acceptance Drift'];
	const sources = titles.map((title) => {
		const source = manifest.tracks.find((track) => track.title === title);
		if (source === undefined) throw new Error(`missing fixture ${title}`);
		return source;
	});
	function verifySources(): void {
		for (const source of sources) {
			expect(
				createHash('sha256')
					.update(readFileSync(join(FIXTURE_ROOT, source.file)))
					.digest('hex')
			).toBe(source.sha256);
		}
	}
	verifySources();
	const audioDir = testInfo.outputPath('audio');
	mkdirSync(audioDir, { recursive: true });
	for (const source of sources) {
		const target = join(audioDir, source.file.split('/').at(-1)!);
		copyFileSync(join(FIXTURE_ROOT, source.file), target);
		expect(createHash('sha256').update(readFileSync(target)).digest('hex')).toBe(source.sha256);
	}
	const post = async (path: string, data: object) => {
		const response = await request.post(`${API_BASE}${path}`, { data });
		expect(response.ok(), `${path}: ${await response.text()}`).toBe(true);
		return response.json();
	};
	const imported = (await post('/api/v1/setup/import/folder', { folders: [audioDir] })) as {
		id: string;
	};
	await expect
		.poll(
			async () => {
				const response = await request.get(`${API_BASE}/api/v1/jobs/${imported.id}`);
				expect(response.ok()).toBe(true);
				const job = (await response.json()) as { status: string; error: unknown };
				if (job.status === 'failed' || job.status === 'cancelled') {
					throw new Error(`fixture import ${job.status}: ${JSON.stringify(job.error)}`);
				}
				return job.status;
			},
			{ timeout: 60_000 }
		)
		.toBe('succeeded');
	const listing = await request.get(`${API_BASE}/api/v1/tracks?limit=1000&available=true`);
	expect(listing.ok()).toBe(true);
	const { items } = (await listing.json()) as { items: { title: string; stable_id: string }[] };
	const ids = titles.map((title) => {
		const track = items.find((track) => track.title === title);
		if (track === undefined) throw new Error(`fixture import omitted ${title}`);
		return track.stable_id;
	});
	const created = (await post('/api/v1/playlists', { name: 'Set master handover #16337' })) as {
		playlist_id: string;
	};
	const base = `/api/v1/playlists/${created.playlist_id}`;
	await post(`${base}/items:add`, { stable_ids: ids.slice(1) });
	const saved = (await post(`${base}/sets`, { name: 'Two entries', stable_ids: ids.slice(1) })) as {
		id: number;
	};
	const events: { url: string; body: unknown }[] = [];
	const orders: Promise<void>[] = [];
	const collectOrder = (response: Response): void => {
		if (response.url().includes('/api/v1/commands/next') && response.status() === 200) {
			orders.push(
				response.json().then((body: unknown) => {
					if (body !== null) events.push({ url: new URL(response.url()).pathname, body });
				})
			);
		}
	};
	page.on('response', collectOrder);
	page.on('request', (request) => {
		if (request.url().includes('/api/v1/commands') && request.postData() !== null) {
			events.push({ url: new URL(request.url()).pathname, body: request.postDataJSON() });
		}
	});
	const snapshots: { phase: string; mirror: Mirror }[] = [];
	async function mirror(phase: string): Promise<Mirror> {
		const response = await request.get(`${API_BASE}/api/v1/state/ui-mirror`);
		expect(response.ok()).toBe(true);
		const state = (await response.json()) as Mirror;
		snapshots.push({ phase, mirror: state });
		return state;
	}
	async function retain(name: string, body: unknown): Promise<void> {
		const path = testInfo.outputPath(name);
		writeFileSync(path, JSON.stringify(body, null, 2), 'utf8');
		await testInfo.attach(name, { path, contentType: 'application/json' });
	}
	await installDestinationTap(page);
	await page.goto('/performance');
	await waitForPerformanceIpc(page);
	try {
		await dispatchPerformance(page, { type: 'autoplay', enabled: false, by_user: true });
		await dispatchPerformance(page, { type: 'auto_play_two_track', enabled: false });
		await dispatchPerformance(page, { type: 'master_volume', value: 0.5 });
		await dispatchPerformance(page, { type: 'load', deck: 1, stable_id: ids[0] });
		await dispatchPerformance(page, { type: 'play', deck: 1, playing: true });
		await expect
			.poll(async () => {
				const state = await mirror('before');
				return !state.mirror_stale && state.master_deck === 1 && state.decks['1'].audible;
			})
			.toBe(true);
		const result = await runFile(
			'uv',
			[
				'run',
				'--locked',
				'python',
				'-c',
				RUN_SET_PLAY,
				API_BASE,
				JSON.stringify({ playlist_id: created.playlist_id, set_id: saved.id, deck: 2 })
			],
			{ cwd: ROOT, timeout: 45_000 }
		);
		const answer: unknown = JSON.parse(result.stdout);
		expect(answer).toMatchObject({ set_id: saved.id, deck: 2, first: ids[1], tracks: 2 });
		await expect
			.poll(async () => {
				const state = await mirror('handover');
				const deck = state.decks['2'];
				return (
					!state.mirror_stale &&
					state.master_deck === 2 &&
					deck.is_master &&
					deck.stable_id === ids[1] &&
					deck.playing &&
					deck.audible &&
					!deck.transport_pending
				);
			})
			.toBe(true);
		const handover = await queryPerformance(page);
		expect(handover.decks[1].playing).toBe(true);
		expect(handover.decks[1].stable_id).toBe(ids[0]);
		await assertRealPreMasterAnalyserOutput(page, 2);
		const audio = await sampleDestinationRms(page, { windowMs: 500, intervalMs: 25 });
		expect(audio.maxRms, 'real destination signal after Set handover').toBeGreaterThan(
			DESTINATION_RMS_FLOOR
		);
		await dispatchPerformance(page, { type: 'seek', deck: 2, position_ms: 15_000 });
		await expect
			.poll(
				async () => {
					const state = await mirror('advance');
					return (
						!state.mirror_stale &&
						Object.values(state.decks).some(
							(deck) =>
								deck.stable_id === ids[2] && deck.playing && deck.audible && !deck.transport_pending
						)
					);
				},
				{ timeout: 25_000, intervals: [100, 250] }
			)
			.toBe(true);
		const advanced = await mirror('advanced');
		const follower = ([1, 2, 3, 4] as const).find(
			(deck) => advanced.decks[String(deck)].stable_id === ids[2]
		);
		if (follower === undefined) throw new Error('second saved entry is not on a deck');
		await assertRealPreMasterAnalyserOutput(page, follower);
		const advancedAudio = await sampleDestinationRms(page, { windowMs: 500, intervalMs: 25 });
		expect(advancedAudio.maxRms).toBeGreaterThan(DESTINATION_RMS_FLOOR);
		await expect
			.poll(async () => {
				const later = await mirror('advancing');
				return (
					later.decks[String(follower)].position.ms - advanced.decks[String(follower)].position.ms
				);
			})
			.toBeGreaterThan(100);
		expect(advanced.decks['1'].stable_id).toBe(ids[0]);
		expect(advanced.decks['1'].playing).toBe(true);
		expect(advanced.decks['1'].audible).toBe(true);
		expect(advanced.decks['1'].duration_ms - advanced.decks['1'].position.ms).toBeGreaterThan(
			20_000
		);
		await retain('tool-result.json', { answer, audio, advancedAudio });
	} finally {
		page.off('response', collectOrder);
		await Promise.all(orders);
		await retain('live-mirrors.json', snapshots);
		await retain('command-events.json', events);
		await retain('fixture-provenance.json', {
			schema: manifest.schema,
			manifest_sha256: createHash('sha256').update(manifestBytes).digest('hex'),
			tracks: sources
		});
		verifySources();
		await dispatchPerformance(page, { type: 'autoplay', enabled: false, by_user: true });
		for (const deck of [1, 2, 3, 4] as const) {
			await dispatchPerformance(page, { type: 'play', deck, playing: false });
			await dispatchPerformance(page, { type: 'unload', deck });
		}
	}
});
