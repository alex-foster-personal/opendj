import { expect, test, type Page } from '@playwright/test';
import type { PersistedAnlzMeta } from '../../src/lib/components/rb/wave/anlz-idb-cache';
import type { AnlzWithVocals } from '../../src/lib/rb/vocals';

const SID = 'c'.repeat(40);
const POINTS = 38400;
const KEY = `${SID}:${POINTS}`;
type CacheModule = typeof import('../../src/lib/components/rb/wave/anlz-idb-cache');
type ApiModule = typeof import('../../src/lib/rb/api-rb');
type Version = { etag: string; payload: AnlzWithVocals };

// Synthesized HTTP dependency data. The subject is the production fetchAnlz
// client and IndexedDB adapter, not the daemon's analysis or ETag generation.
function version(revision: number): Version {
	const bands = {
		length: 3,
		low: [0.1 * revision, 0.7, 0.2],
		mid: [0.3, 0.2 * revision, 0.8],
		high: [0.5, 0.1, 0.3 * revision]
	};
	return {
		etag: `"anlz-browser-${revision}"`,
		payload: {
			stable_id: SID,
			points: POINTS,
			beatgrid_source: 'own',
			beatgrid_own_unavailable_reason: null,
			waveform: { kind: 'tri', preview: bands, detail: bands },
			beatgrid: {
				source: 'own',
				status: 'ok',
				reason: null,
				bpm: 120,
				beat_count: 2,
				beats: [
					{ n: 1, bpm: 120, t: 0 },
					{ n: 2, bpm: 120, t: 0.5 }
				]
			},
			cues: [],
			phrases: [],
			local_waveform: {
				status: 'not_decoded',
				reason: 'Synthesized network fixture has no audio file',
				preview_b64: null,
				preview_max: null
			},
			vocals: { status: 'not_analyzed' }
		}
	};
}

async function serveAnlz(page: Page, current: () => Version) {
	const requests: { validator: string | null; status: number }[] = [];
	await page.route(
		(url) => url.pathname === `/api/v1/tracks/${SID}/anlz`,
		async (route) => {
			expect(new URL(route.request().url()).searchParams.get('points')).toBe(String(POINTS));
			const validator = route.request().headers()['if-none-match'] ?? null;
			const { etag, payload } = current();
			const status = validator === etag ? 304 : 200;
			requests.push({ validator, status });
			// Routing and no-store exclude the HTTP cache. A 304 carries no body;
			// only the real persisted entry can supply the distinctive waveform.
			await route.fulfill({
				status,
				headers: { etag, 'cache-control': 'no-store', 'content-type': 'application/json' },
				...(status === 200 ? { body: JSON.stringify(payload) } : {})
			});
		}
	);
	return requests;
}

async function readStored(page: Page) {
	return page.evaluate(
		async ({ sid, points }) => {
			if (typeof indexedDB === 'undefined') throw new Error('IndexedDB is unavailable');
			const cache = (await import(
				new URL('/src/lib/components/rb/wave/anlz-idb-cache.ts', location.href).href
			)) as CacheModule;
			const store = cache.anlzPersistStore();
			if (store === null) throw new Error('Production ANLZ store is unavailable');
			const key = cache.anlzPersistKey(sid, points);
			return { meta: await store.getMeta(key), body: await store.getBody(key) };
		},
		{ sid: SID, points: POINTS }
	);
}

function storedEntry({ etag, payload }: Version) {
	const body = JSON.stringify(payload);
	return { meta: { key: KEY, etag, bytes: body.length * 2, used: expect.any(Number) }, body };
}

async function waitForCommit(page: Page, expected: Version) {
	// fetchAnlz persists asynchronously. Reading through a subsequent real IDB
	// transaction waits behind the writer; no sleep or direct seeding is needed.
	await expect.poll(() => readStored(page), { timeout: 10_000 }).toEqual(storedEntry(expected));
}

async function fetchAnlz(page: Page) {
	return page.evaluate(
		async ({ sid, points }) => {
			const api = (await import(new URL('/src/lib/rb/api-rb.ts', location.href).href)) as ApiModule;
			return api.fetchAnlz(sid, points);
		},
		{ sid: SID, points: POINTS }
	);
}

async function reloadDocument(page: Page) {
	const before = await page.evaluate(() => {
		const token = crypto.randomUUID();
		document.documentElement.dataset.anlzReloadToken = token;
		return { origin: location.origin, token };
	});
	await expect(page.locator('html')).toHaveAttribute('data-anlz-reload-token', before.token);
	await page.reload();
	expect(
		await page.evaluate(() => ({
			origin: location.origin,
			token: document.documentElement.dataset.anlzReloadToken
		}))
	).toEqual({ origin: before.origin, token: undefined });
}

async function inspectDatabase(page: Page) {
	return page.evaluate(async (key) => {
		const db = await new Promise<IDBDatabase>((resolve, reject) => {
			const request = indexedDB.open('odj-anlz');
			request.onupgradeneeded = () => {
				request.transaction?.abort();
				reject(new Error('Production adapter did not create the ANLZ database'));
			};
			request.onerror = () => reject(request.error);
			request.onsuccess = () => resolve(request.result);
		});
		try {
			const transaction = db.transaction(['meta', 'bodies'], 'readonly');
			const complete = new Promise<void>((resolve, reject) => {
				transaction.oncomplete = () => resolve();
				transaction.onerror = () => reject(transaction.error);
				transaction.onabort = () => reject(transaction.error);
			});
			const read = <T>(request: IDBRequest<T>) =>
				new Promise<T>((resolve, reject) => {
					request.onsuccess = () => resolve(request.result);
					request.onerror = () => reject(request.error);
				});
			const metaStore = transaction.objectStore('meta');
			const [meta, body] = await Promise.all([
				read(metaStore.get(key) as IDBRequest<PersistedAnlzMeta | undefined>),
				read(transaction.objectStore('bodies').get(key) as IDBRequest<string | undefined>),
				complete
			]);
			return {
				version: db.version,
				stores: Array.from(db.objectStoreNames),
				metaKeyPath: metaStore.keyPath,
				meta,
				body
			};
		} finally {
			db.close();
		}
	}, KEY);
}

test('production IndexedDB retains the waveform across reload and reuses it on an empty 304', async ({
	page
}) => {
	const original = version(1);
	const requests = await serveAnlz(page, () => original);
	await page.goto('/');
	expect(await readStored(page)).toEqual({ meta: undefined, body: undefined });
	expect(await fetchAnlz(page)).toEqual(original.payload);
	expect(requests).toEqual([{ validator: null, status: 200 }]);
	await waitForCommit(page, original);
	expect(await inspectDatabase(page)).toEqual({
		version: 1,
		stores: ['bodies', 'meta'],
		metaKeyPath: 'key',
		...storedEntry(original)
	});

	await reloadDocument(page);
	// New document, fresh modules and store handles: this read precedes the
	// fetch, independently proving the database survived document teardown.
	expect(await readStored(page)).toEqual(storedEntry(original));
	const reused = await fetchAnlz(page);
	expect(reused).toEqual(original.payload);
	expect(reused.waveform).toEqual(original.payload.waveform);
	expect(requests).toEqual([
		{ validator: null, status: 200 },
		{ validator: original.etag, status: 304 }
	]);
});

test('a fresh 200 replaces the persisted body and validator for the next reload', async ({
	page
}) => {
	const original = version(1);
	const replacement = version(2);
	let current = original;
	const requests = await serveAnlz(page, () => current);
	await page.goto('/');
	expect(await readStored(page)).toEqual({ meta: undefined, body: undefined });
	expect(await fetchAnlz(page)).toEqual(original.payload);
	await waitForCommit(page, original);

	await reloadDocument(page);
	expect(await readStored(page)).toEqual(storedEntry(original));
	current = replacement;
	expect(await fetchAnlz(page)).toEqual(replacement.payload);
	await waitForCommit(page, replacement);

	await reloadDocument(page);
	expect(await readStored(page)).toEqual(storedEntry(replacement));
	const reused = await fetchAnlz(page);
	expect(reused).toEqual(replacement.payload);
	expect(reused.waveform).toEqual(replacement.payload.waveform);
	expect(requests).toEqual([
		{ validator: null, status: 200 },
		{ validator: original.etag, status: 200 },
		{ validator: replacement.etag, status: 304 }
	]);
});
