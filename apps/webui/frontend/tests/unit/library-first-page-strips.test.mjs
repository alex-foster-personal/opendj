/**
 * #14915 (the maintainer, Fri 13 Nov 2026: waveforms "so they appear when app opens"):
 * the boot first page is a full listing with its strips, and the strip-less
 * index that replaces it keeps them, so the first screen paints strips with
 * its text and never blanks them or asks for them again. Later rows still
 * fill in batches. Drives the real fill, row mapping and strip filler.
 */
import assert from 'node:assert/strict';
import { before, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';

let fill;
let strips;
let wire;
let contract;

before(async () => {
	fill = await loadTypeScriptModule('src/lib/components/rb/browser/fill-all-tracks.ts');
	strips = await loadTypeScriptModule('src/lib/rb/preview-strip-fill.ts');
	wire = await loadTypeScriptModule('src/lib/components/rb/browser/browser-row-wire.ts');
	contract = await loadTypeScriptModule('src/lib/components/rb/browser/pane-contract.svelte.ts');
});

const STRIP = Buffer.from(new Uint8Array(360).fill(5)).toString('base64');
const FIRST_PAGE = 100;
const LIBRARY = 600;
const DEFERRED = [
	'preview_b64',
	'preview_max',
	'vocals',
	'artwork_available',
	'artwork_status',
	'stems'
];

/** A full listing row; every fifth one has no strip on disk yet. */
function listWire(i) {
	const strip = i % 5 !== 0;
	return {
		stable_id: `s${String(i).padStart(4, '0')}`,
		title: `Title ${i}`,
		artist: 'Lumen Fields',
		album: null,
		key: '8A',
		bpm: 124,
		rating: 0,
		notes: null,
		duration_ms: 180_000,
		genre: null,
		energy: null,
		energy_source: null,
		energy_reason: 'no Mixed In Key value',
		file_availability: 'present',
		file_exists: true,
		file_path: `/m/${i}.mp3`,
		is_streaming: false,
		has_remote_copy: false,
		cloud_transfer: null,
		has_rb_mapping: false,
		quality: null,
		play_count: 0,
		preview_b64: strip ? STRIP : null,
		preview_max: strip ? 5 : null,
		vocals: { status: 'not_analyzed' },
		stems: { status: 'none' },
		artwork_available: true,
		artwork_status: 'ok',
		lyrics: null,
		grid_quality: null,
		is_remix: false,
		is_radio_edit: false
	};
}

function indexWire(i) {
	const item = listWire(i);
	for (const k of DEFERRED) delete item[k];
	return item;
}

/** Boot on All Tracks: the first page lands, then the index; returns the pane and its row arrays as published. */
async function bootAllTracks() {
	const pane = contract.createPaneStore();
	const seq = pane.beginLoad('all', 'All Tracks');
	const published = [];
	let index;
	const indexPromise = new Promise((r) => (index = r));
	const done = fill.fillAllTracksFromIndex({
		pane: {
			...pane,
			isCurrentLoad: (s) => pane.isCurrentLoad(s),
			updateLoadProgress: (s, loaded, total) => pane.updateLoadProgress(s, loaded, total),
			get rows() {
				return pane.rows;
			},
			set rows(rows) {
				published.push(rows);
				pane.rows = rows;
			}
		},
		seq,
		held: null,
		loadIndex: () => indexPromise,
		firstPage: async () => ({
			items: Array.from({ length: FIRST_PAGE }, (_, i) => listWire(i)),
			next_cursor: 'c'
		}),
		mapRow: (item, order) => wire.rowFromIndexWire(item, order),
		progressTotal: LIBRARY,
		carryAssets: wire.carryPaintedRowAssets
	});
	await new Promise((r) => setImmediate(r));
	const beforeIndex = published.length;
	index(Array.from({ length: LIBRARY }, (_, i) => indexWire(i)));
	await done;
	return { pane, published, beforeIndex };
}

/** Run the strip filler over a window of rows; returns each batch it asked for. */
async function askedFor(rows, start, end) {
	const batches = [];
	const timers = [];
	const filler = new strips.PreviewStripFiller({
		fetchBatch: async (ids) => {
			batches.push(ids);
			return { strips: {}, pending: [] };
		},
		onStrip: () => {},
		onError: (e) => assert.fail(String(e)),
		now: () => 0,
		setTimer: (fn) => timers.push(fn),
		clearTimer: () => {}
	});
	filler.setVisible(strips.stripLessIdsNear(rows, start, end, end - start, () => false));
	while (timers.length > 0) {
		timers.shift()();
		await new Promise((r) => setImmediate(r));
	}
	return batches;
}

const hasStrip = (i) => i % 5 !== 0;

test('[if] the app opens on a library view [then] the first page s row assets come with it, before the index response [else stop].', async () => {
	const { published, beforeIndex } = await bootAllTracks();
	assert.equal(beforeIndex, 1, 'the first page painted before the index answered');
	const first = published[0];
	assert.ok(
		first
			.slice(0, 40)
			.filter((_, i) => hasStrip(i))
			.every((r) => r.strip !== null)
	);
	const asked = (await askedFor(published.at(-1), 0, 40)).flat();
	assert.ok(
		asked.every((id) => !hasStrip(Number(id.slice(1)))),
		'no first-page row with a strip is asked again'
	);
});

test('[if] the index and the first page both resolve [then] the first 40 rows keep strips in every frame with their text [else stop].', async () => {
	const { published } = await bootAllTracks();
	for (const rows of published) {
		for (let i = 0; i < 40; i += 1) {
			assert.equal(rows[i].title, `Title ${i}`);
			assert.equal(
				rows[i].strip !== null,
				hasStrip(i),
				`row ${i} strip in frame ${published.indexOf(rows)}`
			);
		}
	}
	const last = published.at(-1);
	assert.equal(last.length, LIBRARY);
	assert.equal(last[1].artwork_status, 'ok', 'the cover verdict is carried with the strip');
});

test('[if] the user scrolls past the first page [then] later rows still fill in batches as today [else stop].', async () => {
	const { published } = await bootAllTracks();
	const batches = await askedFor(published.at(-1), 300, 340);
	assert.equal(batches.length, 1);
	assert.ok(batches[0].length > 40 && batches[0].length <= strips.STRIP_FILL_MAX_IDS);
	assert.ok(batches[0].includes('s0320'));
	assert.ok(
		published
			.at(-1)
			.slice(0, 40)
			.some((r) => r.strip !== null),
		'the first screen kept its strips'
	);
});

test('[if] boot finishes [then] at most 1 row-assets request was sent for the first page, for its strip-less rows only [else stop].', async () => {
	const { published } = await bootAllTracks();
	const batches = await askedFor(published.at(-1), 0, FIRST_PAGE);
	const firstPage = batches
		.map((b) => b.filter((id) => Number(id.slice(1)) < FIRST_PAGE))
		.filter((b) => b.length > 0);
	assert.ok(firstPage.length <= 1);
	assert.deepEqual(
		firstPage.flat().sort(),
		Array.from({ length: FIRST_PAGE }, (_, i) => i)
			.filter((i) => !hasStrip(i))
			.map((i) => `s${String(i).padStart(4, '0')}`)
	);
});
