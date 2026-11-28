/**
 * #14914 (the maintainer, Fri 13 Nov 2026: "waveform previews should be generated once
 * then loaded from file just like the beat grids"): the /anlz bodies a deck
 * loaded, kept in IndexedDB across restarts with the ETag they were served
 * under. `fetchAnlz` sends that ETag as If-None-Match and paints the kept
 * body only on a 304, so the server still decides freshness: a re-analysed
 * file, an edited grid or a switched analysis source changes the body, so
 * its ETag, and the new body replaces the kept one. Nothing kept is ever
 * painted without the server's say-so.
 *
 * The Electron page's origin is `opendj.localhost:7700` across launches
 * (PREFERRED_ENGINE_PORT); on the rare fallback port the store starts empty,
 * which only costs the full fetch this cache saves.
 */
import { ANLZ_PERSIST_BYTE_CAP } from './anlz-cache-caps';

/** One kept /anlz body: what is needed to revalidate it and to evict it. */
export interface PersistedAnlzMeta {
	key: string;
	etag: string;
	bytes: number;
	used: number;
}

/** Where the kept bodies live: IndexedDB in the app, a Map in unit tests. */
export interface AnlzPersistStore {
	getMeta(key: string): Promise<PersistedAnlzMeta | undefined>;
	getBody(key: string): Promise<string | undefined>;
	put(meta: PersistedAnlzMeta, body: string): Promise<void>;
	touch(key: string, used: number): Promise<void>;
	delete(key: string): Promise<void>;
	listMeta(): Promise<PersistedAnlzMeta[]>;
}

/** The kept-body key: one per track and waveform resolution. */
export function anlzPersistKey(stable_id: string, points: number | null): string {
	return `${stable_id}:${points ?? 'server-default'}`;
}

/** Keys to evict, least recently used first, so the kept bytes fit under `cap`. */
export function anlzPersistEvictions(metas: readonly PersistedAnlzMeta[], cap: number): string[] {
	let total = metas.reduce((sum, m) => sum + m.bytes, 0);
	const evict: string[] = [];
	for (const m of [...metas].sort((a, b) => a.used - b.used)) {
		if (total <= cap) break;
		evict.push(m.key);
		total -= m.bytes;
	}
	return evict;
}

let _clock = 0;
/** A strictly increasing use stamp, so two writes in one millisecond still order. */
function _now(): number {
	_clock = Math.max(_clock + 1, Date.now());
	return _clock;
}

/** The kept body and ETag for `key`, or null when none is kept or the store fails. */
export async function readPersistedAnlz(
	store: AnlzPersistStore,
	key: string
): Promise<{ etag: string; body: string } | null> {
	try {
		const meta = await store.getMeta(key);
		if (meta === undefined) return null;
		const body = await store.getBody(key);
		if (body === undefined) return null;
		return { etag: meta.etag, body };
	} catch {
		return null;
	}
}

/** Mark a kept body used now (a 304 served it), for LRU eviction. */
export async function touchPersistedAnlz(store: AnlzPersistStore, key: string): Promise<void> {
	await store.touch(key, _now());
}

/** Keep `body` under `key` with its ETag, then evict least recently used bodies past `cap`. */
export async function persistAnlz(
	store: AnlzPersistStore,
	key: string,
	etag: string,
	body: string,
	cap: number = ANLZ_PERSIST_BYTE_CAP
): Promise<void> {
	const bytes = body.length * 2;
	if (bytes > cap) return;
	await store.put({ key, etag, bytes, used: _now() }, body);
	for (const victim of anlzPersistEvictions(await store.listMeta(), cap))
		await store.delete(victim);
}

/** An in-memory store, for unit tests and pages with no IndexedDB. */
export function memoryAnlzPersistStore(): AnlzPersistStore {
	const metas = new Map<string, PersistedAnlzMeta>();
	const bodies = new Map<string, string>();
	return {
		getMeta: async (key) => metas.get(key),
		getBody: async (key) => bodies.get(key),
		put: async (meta, body) => {
			metas.set(meta.key, { ...meta });
			bodies.set(meta.key, body);
		},
		touch: async (key, used) => {
			const meta = metas.get(key);
			if (meta !== undefined) meta.used = used;
		},
		delete: async (key) => {
			metas.delete(key);
			bodies.delete(key);
		},
		listMeta: async () => [...metas.values()].map((m) => ({ ...m }))
	};
}

const DB_NAME = 'odj-anlz';
const META = 'meta';
const BODIES = 'bodies';

function _request<T>(req: IDBRequest<T>): Promise<T> {
	return new Promise((resolve, reject) => {
		req.onsuccess = () => resolve(req.result);
		req.onerror = () => reject(req.error);
	});
}

/** The IndexedDB store, or null when this page has no IndexedDB. */
export function indexedDbAnlzPersistStore(
	idb: IDBFactory | undefined = globalThis.indexedDB
): AnlzPersistStore | null {
	if (idb === undefined) return null;
	let opening: Promise<IDBDatabase> | null = null;
	const db = (): Promise<IDBDatabase> => {
		opening ??= new Promise((resolve, reject) => {
			const req = idb.open(DB_NAME, 1);
			req.onupgradeneeded = () => {
				req.result.createObjectStore(META, { keyPath: 'key' });
				req.result.createObjectStore(BODIES);
			};
			req.onsuccess = () => resolve(req.result);
			req.onerror = () => {
				opening = null;
				reject(req.error);
			};
		});
		return opening;
	};
	const tx = async (mode: IDBTransactionMode) => (await db()).transaction([META, BODIES], mode);
	const done = (t: IDBTransaction): Promise<void> =>
		new Promise((resolve, reject) => {
			t.oncomplete = () => resolve();
			t.onerror = () => reject(t.error);
			t.onabort = () => reject(t.error);
		});
	return {
		getMeta: async (key) =>
			(await _request((await tx('readonly')).objectStore(META).get(key))) as
				PersistedAnlzMeta | undefined,
		getBody: async (key) =>
			(await _request((await tx('readonly')).objectStore(BODIES).get(key))) as string | undefined,
		put: async (meta, body) => {
			const t = await tx('readwrite');
			t.objectStore(META).put(meta);
			t.objectStore(BODIES).put(body, meta.key);
			await done(t);
		},
		touch: async (key, used) => {
			const t = await tx('readwrite');
			const meta = (await _request(t.objectStore(META).get(key))) as PersistedAnlzMeta | undefined;
			if (meta !== undefined) t.objectStore(META).put({ ...meta, used });
			await done(t);
		},
		delete: async (key) => {
			const t = await tx('readwrite');
			t.objectStore(META).delete(key);
			t.objectStore(BODIES).delete(key);
			await done(t);
		},
		listMeta: async () =>
			(await _request((await tx('readonly')).objectStore(META).getAll())) as PersistedAnlzMeta[]
	};
}

let _store: AnlzPersistStore | null | undefined;

/** The store `fetchAnlz` keeps bodies in: IndexedDB, unless a test installed another. */
export function anlzPersistStore(): AnlzPersistStore | null {
	if (_store === undefined) _store = indexedDbAnlzPersistStore();
	return _store;
}

/** Install the store `fetchAnlz` uses (unit tests), or null for none. */
export function setAnlzPersistStore(store: AnlzPersistStore | null): void {
	_store = store;
}
