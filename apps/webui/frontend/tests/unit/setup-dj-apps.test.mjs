import assert from 'node:assert/strict';
import { after, afterEach, before, beforeEach, test } from 'node:test';

import { loadTypeScriptModule } from './load-typescript.mjs';
import { jsonResponse } from './setup-fixtures.mjs';

const API_BASE = 'https://setup-dj-apps.example.test';

let mod;
let originalFetch;

before(async () => {
	mod = await loadTypeScriptModule('tests/unit/fixtures/setup-dj-apps-entry.ts', {
		viteApiBase: API_BASE
	});
	originalFetch = globalThis.fetch;
});

after(() => {
	globalThis.fetch = originalFetch;
	mod.capabilities._resetForTests();
});

beforeEach(() => {
	globalThis.fetch = originalFetch;
	mod.capabilities._resetForTests();
	mod.capabilities.flavor = 'engine';
});

afterEach(() => {
	globalThis.fetch = originalFetch;
	mod.capabilities._resetForTests();
});

function row(vendor, overrides = {}) {
	return { vendor, path: null, status: 'absent', ...overrides };
}

test('detection returns the generated-client wrapper unchanged', async () => {
	// Synthesized test data: this is the captured shape returned by the daemon.
	const payload = {
		apps: [
			row('serato', {
				path: '/Users/USER/Music/_Serato_',
				status: 'present',
				tracks: 120,
				playlists: 8
			})
		]
	};
	let captured;
	globalThis.fetch = async (request) => {
		captured = request;
		return jsonResponse(payload);
	};

	assert.deepEqual(await mod.detectDjApps(), payload);
	assert.equal(captured.method, 'GET');
	assert.equal(new URL(captured.url).pathname, '/api/v1/setup/detect/dj-apps');
});

test('detection forwards an abort signal to the generated request', async () => {
	let captured;
	globalThis.fetch = (request) =>
		new Promise((_, reject) => {
			captured = request;
			request.signal.addEventListener(
				'abort',
				() => reject(new DOMException('The operation was aborted.', 'AbortError')),
				{ once: true }
			);
		});
	const controller = new AbortController();
	const pending = mod.detectDjApps(controller.signal);
	controller.abort();

	await assert.rejects(pending, { name: 'AbortError' });
	assert.equal(captured.signal.aborted, true);
});

test('detection refuses legacy and unknown daemons without a request', async () => {
	let fetchCount = 0;
	globalThis.fetch = async () => {
		fetchCount += 1;
		return jsonResponse({ apps: [] });
	};

	mod.capabilities.flavor = 'legacy';
	await assert.rejects(mod.detectDjApps(), /setup API not offered by this daemon/);
	mod.capabilities.flavor = 'unknown';
	await assert.rejects(mod.detectDjApps(), /daemon not identified yet/);
	assert.equal(fetchCount, 0);
});

test('import sends the exact vendor and source and returns the accepted job', async () => {
	// Synthesized test data: the job body follows the generated JobOut contract.
	const job = {
		attempt: 1,
		created_at: '2026-11-21T00:00:00Z',
		id: 'job-dj-app-1',
		kind: 'setup.import-dj-app',
		owner_boot_id: 'boot-test',
		payload: { vendor: 'serato', source: ' /Users/USER/Music/_Serato_ ' },
		progress: 0,
		status: 'queued'
	};
	let captured;
	globalThis.fetch = async (request) => {
		captured = request;
		return jsonResponse(job, 202);
	};

	const result = await mod.startDjAppImport('serato', ' /Users/USER/Music/_Serato_ ');
	assert.deepEqual(result, { ok: true, job });
	assert.equal(captured.method, 'POST');
	assert.equal(new URL(captured.url).pathname, '/api/v1/setup/import/dj-app');
	assert.deepEqual(await captured.json(), {
		vendor: 'serato',
		source: ' /Users/USER/Music/_Serato_ '
	});
});

test('import returns structured daemon refusals verbatim, including future codes', async () => {
	const cases = [
		{
			status: 409,
			code: 'import_already_running',
			message: 'another import is running; wait for it to finish.'
		},
		{
			status: 422,
			code: 'source_not_readable',
			message: 'The source cannot be read: permission denied.'
		},
		{
			status: 418,
			code: 'future_setup_refusal',
			message: 'A new daemon refusal with punctuation: keep it.'
		}
	];

	for (const expected of cases) {
		globalThis.fetch = async () =>
			jsonResponse({ detail: { code: expected.code, message: expected.message } }, expected.status);
		assert.deepEqual(await mod.startDjAppImport('mixxx', '/tmp/USER/Mixxx'), {
			ok: false,
			status: expected.status,
			code: expected.code,
			message: expected.message
		});
	}
});

test('import preserves FastAPI list validation errors through the shared decoder', async () => {
	globalThis.fetch = async () =>
		new Response(JSON.stringify({ detail: [{ loc: ['body', 'source'], msg: 'required' }] }), {
			status: 422,
			statusText: 'validation details are a list',
			headers: { 'content-type': 'application/json' }
		});

	assert.deepEqual(await mod.startDjAppImport('djay', '/tmp/USER/djay'), {
		ok: false,
		status: 422,
		code: 'HTTP_422',
		message: 'validation details are a list'
	});
});

test('legacy and unknown import flavors return local refusal results without fetching', async () => {
	let fetchCount = 0;
	globalThis.fetch = async () => {
		fetchCount += 1;
		return jsonResponse({});
	};

	mod.capabilities.flavor = 'legacy';
	assert.deepEqual(await mod.startDjAppImport('serato', '/tmp/USER/Serato'), {
		ok: false,
		status: null,
		code: 'setup_unavailable',
		message: 'setup API not offered by this daemon (no /api/v1/setup on a legacy boot)'
	});
	mod.capabilities.flavor = 'unknown';
	assert.deepEqual(await mod.startDjAppImport('serato', '/tmp/USER/Serato'), {
		ok: false,
		status: null,
		code: 'setup_unavailable',
		message: 'daemon not identified yet: GET /api/v1/health has not answered'
	});
	assert.equal(fetchCount, 0);
});

test('import rethrows network failures', async () => {
	const failure = new TypeError('network down');
	globalThis.fetch = async () => {
		throw failure;
	};

	await assert.rejects(mod.startDjAppImport('virtualdj', '/tmp/USER/VirtualDJ'), failure);
});

test('a readable Serato row becomes a card and absent apps stay in input order in the fold', () => {
	const rows = [
		row('serato', {
			path: '/Users/USER/Music/_Serato_',
			status: 'present',
			tracks: 120,
			playlists: 8
		}),
		row('traktor'),
		row('rekordbox-xml'),
		row('djay'),
		row('virtualdj'),
		row('mixxx')
	];
	const before = structuredClone(rows);
	const result = mod.djAppCards(rows);

	assert.equal(result.foldLabel, 'Other apps');
	assert.equal(result.cards.length, 1);
	assert.deepEqual(result.cards[0], {
		vendor: 'serato',
		displayName: 'Serato DJ',
		path: '/Users/USER/Music/_Serato_',
		displayPath: '~/Music/_Serato_',
		tracks: 120,
		playlists: 8,
		countText: '120 tracks, 8 playlists',
		countTitle:
			'Counts read from the detected source; they are not necessarily new additions to Open DJ.'
	});
	assert.deepEqual(
		result.fold.map((item) => [item.vendor, item.displayName, item.statusText]),
		[
			['traktor', 'Traktor', 'Not found'],
			['rekordbox-xml', 'rekordbox XML', 'Not found'],
			['djay', 'djay', 'Not found'],
			['virtualdj', 'VirtualDJ', 'Not found'],
			['mixxx', 'Mixxx', 'Not found']
		]
	);
	assert.deepEqual(rows, before);
});

test('denied and incomplete rows are folded without exposing reader internals', () => {
	const result = mod.djAppCards([
		row('serato', {
			status: 'denied',
			path: '/Users/USER/Music/_Serato_',
			error: 'Permission denied'
		}),
		row('traktor', {
			status: 'present',
			path: '/Users/USER/Music/Traktor',
			error: 'sqlite internals'
		}),
		row('rekordbox-xml', {
			status: 'present',
			path: '/Users/USER/Music/rb.xml',
			tracks: null,
			playlists: 0
		}),
		row('djay', { status: 'present', path: null, tracks: 1, playlists: 1 })
	]);

	assert.equal(result.cards.length, 0);
	assert.equal(result.fold.length, 4);
	assert.deepEqual(
		result.fold.map((item) => ({
			vendor: item.vendor,
			readable: item.readable,
			reason: item.reason,
			statusText: item.statusText
		})),
		[
			{ vendor: 'serato', readable: false, reason: 'not_readable', statusText: 'Not readable' },
			{ vendor: 'traktor', readable: false, reason: 'not_readable', statusText: 'Not readable' },
			{
				vendor: 'rekordbox-xml',
				readable: false,
				reason: 'not_readable',
				statusText: 'Not readable'
			},
			{ vendor: 'djay', readable: false, reason: 'not_readable', statusText: 'Not readable' }
		]
	);
	assert.ok(result.fold.every((item) => !JSON.stringify(item).includes('sqlite internals')));
});

test('all vendor labels, zero and singular counts, and platform path shortening are stable', () => {
	const result = mod.djAppCards([
		row('serato', { status: 'present', path: '/Users/USER/Music/Serato', tracks: 0, playlists: 0 }),
		row('traktor', {
			status: 'present',
			path: '/home/USER/Music/Traktor',
			tracks: 1,
			playlists: 1
		}),
		row('rekordbox-xml', {
			status: 'present',
			path: 'C:\\Users\\USER\\Music\\rekordbox.xml',
			tracks: 2,
			playlists: 3
		}),
		row('djay', { status: 'present', path: '/tmp/USER/djay', tracks: 4, playlists: 5 }),
		row('virtualdj', { status: 'present', path: '/tmp/USER/VirtualDJ', tracks: 6, playlists: 7 }),
		row('mixxx', { status: 'present', path: '/tmp/USER/Mixxx', tracks: 8, playlists: 9 })
	]);

	assert.deepEqual(
		result.cards.map((card) => [card.displayName, card.countText]),
		[
			['Serato DJ', '0 tracks, 0 playlists'],
			['Traktor', '1 track, 1 playlist'],
			['rekordbox XML', '2 tracks, 3 playlists'],
			['djay', '4 tracks, 5 playlists'],
			['VirtualDJ', '6 tracks, 7 playlists'],
			['Mixxx', '8 tracks, 9 playlists']
		]
	);
	assert.deepEqual(
		result.cards.map((card) => card.displayPath),
		[
			'~/Music/Serato',
			'~/Music/Traktor',
			'~/Music/rekordbox.xml',
			'.../USER/djay',
			'.../USER/VirtualDJ',
			'.../USER/Mixxx'
		]
	);
	assert.deepEqual(mod.djAppCards([]), { cards: [], fold: [], foldLabel: 'Other apps' });
});

test('summary counts use the documented five denominators', () => {
	assert.equal(
		mod.djImportSummary({
			vendor: 'serato',
			source: '/Users/USER/Music/_Serato_',
			entries_seen: 120,
			playlists_written: 8,
			fields_kept: { bpm: 2, key: 4 },
			fields_written: { bpm: 3, key: 6 },
			entries_dropped_by_reader: 2,
			tracks_skipped: 1,
			tracks_skipped_deleted: 2,
			files_missing: 99,
			cues_skipped: 88,
			playlist_entries_unresolved: 77,
			reader_notes: { cues: 66 }
		}),
		'Read 120 tracks and saved 8 playlists; kept 6 existing values, wrote 9 values, and dropped 5 entries.'
	);
	assert.equal(
		mod.djImportSummary({
			dry_run: true,
			entries_seen: 1,
			playlists_written: 1,
			fields_kept: { bpm: 1 },
			fields_written: { key: 1 }
		}),
		'Would read 1 track and save 1 playlist; keep 1 existing value, write 1 value, and drop 0 entries.'
	);
	assert.equal(
		mod.djImportSummary({}),
		'Read 0 tracks and saved 0 playlists; kept 0 existing values, wrote 0 values, and dropped 0 entries.'
	);
	assert.ok(!mod.djImportSummary({ entries_seen: Number.NaN }).match(/undefined|NaN/));
});
