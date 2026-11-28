// requirement: EDGESAMP-15171
/**
 * Found Mon 16 Nov testing the installed build on silver: a loop hot cue saved after the page
 * loaded never reached the edge sampler. The engine's GET /api/v1/sampler/slots listed the new
 * slot within 1-3 s, but the page store only refetches the catalogue at start, on a master change
 * (rate limited), after capture and after delete, so `sampler_trigger slot_id=<new>` answered
 * "sampler: no slot <id>" for 60 s and more, even across sampler_enabled off/on.
 *
 * Regression lines:
 * - if a slot the engine lists after load is triggered by slot_id then the bus says "no slot"
 *   instead of the engine playing it
 * - if a slot id the engine does not list is triggered then the bus stays quiet instead of rejecting
 *
 * Fixed: a slot_id the store does not know refetches the catalogue once before rejecting.
 */
import assert from 'node:assert/strict';
import { test } from 'node:test';

import { loadRuneModule } from './load-rune-module.mjs';

const ENTRY = [
	"export * from '$lib/player/sampler/sampler-store.svelte';",
	"export { applySamplerCommand } from '$lib/player/sampler/sampler-ipc';"
].join('\n');

const slot = (id) => ({
	slot_id: id,
	stable_id: `t-${id}`,
	source: 'loop_hot_cue',
	cue_letter: 'H',
	in_ms: 0,
	out_ms: 8000,
	beats: 16,
	native_bpm: 124,
	key: '8A',
	energy: null,
	color: '#3fa7ff',
	title: `Track ${id}`,
	artist: 'Artist',
	name: null,
	description: '',
	vector: null,
	settings: {
		launch: 'bar',
		key: 'auto',
		tempo: 'match',
		mode: 'loop',
		repeat: 'loop',
		downbeat_offset: 0,
		level: 80
	},
	flags: { broken: false, remix: false, vocals: false, offline: false },
	peaks: { low: [0.5], mid: [0.5], high: [0.5] },
	stems_ready: false,
	stem_parts: null
});

/** A fetch answering the sampler read routes from a live catalogue the test can grow. */
function samplerFetch(catalogue) {
	const json = (body) => new Response(JSON.stringify(body), { status: 200 });
	return async (url) => {
		const u = new URL(String(url));
		if (u.pathname.endsWith('/slots')) {
			const offset = Number(u.searchParams.get('offset') ?? 0);
			const limit = Number(u.searchParams.get('limit') ?? catalogue.length);
			return json({
				slots: catalogue.slice(offset, offset + limit),
				total: catalogue.length,
				skipped_no_grid: 0,
				rekordbox: 'ok'
			});
		} else if (u.pathname.endsWith('/sets')) return json({ sets: [] });
		else if (u.pathname.endsWith('/pins')) return json({ pins: [] });
		return new Response('no route', { status: 404 });
	};
}

function fakeEngine() {
	const calls = [];
	return {
		calls,
		engine: {
			toggle: async (s) => void calls.push(['toggle', s.slot_id]),
			stop: (id) => void calls.push(['stop', id]),
			preview: async (s) => void calls.push(['preview', s.slot_id]),
			stopPreview: () => undefined,
			reside: () => undefined,
			phase: () => 'free'
		}
	};
}

test('a loop hot cue saved after load is triggerable by slot_id', async () => {
	/** [if] the engine lists a new hot cue slot after load and the bus triggers it [then] the engine plays it and an unknown id still rejects, [else stop]. */
	const catalogue = [slot('s0'), slot('s1')];
	const S = await loadRuneModule(ENTRY);
	S.setSamplerFetch(samplerFetch(catalogue));
	await S.loadSampler();
	const { engine, calls } = fakeEngine();
	S.registerSamplerEngine(engine);

	catalogue.push(slot('hc-new')); // hot_cue_save 1 H landed; the engine now lists it
	await S.applySamplerCommand({ type: 'sampler_trigger', slot_id: 'hc-new' });
	assert.deepEqual(calls, [['toggle', 'hc-new']]);
	await assert.rejects(
		S.applySamplerCommand({ type: 'sampler_trigger', slot_id: 'never-saved' }),
		/no slot never-saved/
	);
});
