/**
 * Shared booth wiring (slice S2b): the engine stream, the feed, and the mirror, behind the lazy
 * boundary (B2BBOOTH-31). The Link store (`link-session.svelte.ts`, itself in the Link chunk)
 * imports this module dynamically, and only after its engine answered `GET /api/v1/b2b/booth`
 * (the shared booth flag is on); this module imports the mirror dynamically, and only once the
 * engine says the booth is live. A Link session with the booth off downloads none of it.
 *
 * Requirements:
 *   ✔︎ ✅ 🎯 B2BBOOTH-38 the mirror installs when the engine's booth goes live, and only then.
 *     [if] the engine stream says live [then] the mirror loads and installs once
 *     [if] it says off again [then] the mirror uninstalls; live again installs it again
 *     [if] the wire stops while the mirror is still loading [then] nothing is installed
 *     [if] the mirror fails to install [then] it is logged and not retried until the booth leaves live
 *   ✔︎ B2BBOOTH-122 going live shows the four-deck view on both laptops.
 *     [if] the mirror installs [then] showFourDecks runs once (the deck layout goes to MORE if it was LESS)
 *     [if] the booth stays live [then] it is not run again, so a DJ who collapses decks 3 and 4 keeps that
 *   ✔︎ B2BBOOTH-103 a booth load is described and resolved by this laptop's engine (S5's transfer).
 *     [if] the DJ loads an own track [then] its descriptor comes from GET /booth/describe/{id}
 *     [if] a committed load is receiving [then] it waits; ready/owned/local resolves to the engine's stable_id
 *     [if] the transfer failed, or never resolves within the timeout [then] it rejects with the reason, never another track
 *   ✔︎ ✅ 🎯 B2BBOOTH-113 the resolver follows the engine's decks push, not a 250 ms poll.
 *     [if] the push carries the committed track's resolution [then] it settles from the push, with no GET /transfer
 *     [if] the push has nothing for the track [then] a 2 s safety poll asks GET /transfer, never another deck's track
 */

import { API_BASE } from '$lib/api/base';

import { BOOTH_PATH, boothStore, type BoothStore } from './booth.svelte';
import { boothMirrorFeed, type BoothFeedStore } from './booth-feed';
import type { BoothMirrorDeps, BoothMirrorFeed, BoothMirrorHandle } from './booth-mirror.svelte';
import type { BoothDeckResolution, BoothDeckView } from './booth-protocol';
import type { BoothTrack } from './booth-remote';

/** A committed load settles from the engine's `decks` push (B2BBOOTH-113); this slow poll of the
 * transfer status is only the safety net for a push that never names the track. */
export const BOOTH_RESOLVE_SAFETY_POLL_MS = 2000;
export const BOOTH_RESOLVE_TIMEOUT_MS = 180_000;

/** The engine's decks push as the resolver reads it: the store's `view.decks` and its `decks` events. */
export interface BoothDecksSource {
	decks(): readonly BoothDeckView[];
	/** `cb` runs on every decks push; returns the unsubscribe. */
	onDecks(cb: () => void): () => void;
}

/** The store's decks push as a `BoothDecksSource` (a snapshot also emits `decks`). */
export function boothDecksSource(
	store: Pick<BoothFeedStore, 'view' | 'subscribe'>
): BoothDecksSource {
	return {
		decks: () => store.view.decks ?? [],
		onDecks: (cb) =>
			store.subscribe((event) => {
				if (event.type === 'decks') cb();
			})
	};
}

export interface BoothTransferDepsOptions {
	/** Engine base URL (default: this page's API base). */
	base?: string;
	fetch?: typeof fetch;
	sleep?: (ms: number) => Promise<void>;
	nowMs?: () => number;
	/** The engine's decks push (B2BBOOTH-113); without it the resolver polls slowly. */
	decks?: BoothDecksSource;
}

interface TransferTrack {
	sha256: string;
	owner_track_id: string;
	state: 'queued' | 'resolving' | 'receiving' | 'ready' | 'owned' | 'local' | 'failed';
	stable_id: string | null;
	reason: string | null;
	error: string | null;
	percent: number;
}

async function _getJson(send: typeof fetch, url: string, what: string): Promise<unknown> {
	const response = await send(url, { cache: 'no-store' });
	const body = (await response.json()) as { detail?: { code?: string; message?: string } };
	if (!response.ok)
		throw new Error(
			`${what}: GET ${url} answered ${response.status} ${body.detail?.code ?? ''} ${body.detail?.message ?? ''}`.trim()
		);
	return body;
}

/** One look at how this laptop resolved `track`: its stable_id, a failure, or still waiting (`last`). */
type ResolveLook =
	| { kind: 'ready'; stableId: string }
	| { kind: 'failed'; reason: string }
	| { kind: 'waiting'; last: string };

function _lookAt(
	title: string,
	state: string,
	stableId: string | null | undefined,
	reason: string
): ResolveLook {
	if (state === 'ready' || state === 'owned' || state === 'local') {
		if (stableId === null || stableId === undefined)
			throw new Error(`resolve ${title}: the engine says ${state} with no stable_id`);
		return { kind: 'ready', stableId };
	}
	if (state === 'failed') return { kind: 'failed', reason };
	return { kind: 'waiting', last: reason };
}

const _sameTrack = (a: { sha256: string; owner_track_id: string }, b: BoothTrack): boolean =>
	a.sha256 === b.sha256 && a.owner_track_id === b.owner_track_id;

/** The pushed resolution of the deck holding `track`, or null when no deck names it yet. */
function _pushedLook(decks: readonly BoothDeckView[], track: BoothTrack): ResolveLook | null {
	const view = decks.find(
		(d) => d.track !== null && d.resolution !== null && _sameTrack(d.track, track)
	);
	if (view === undefined) return null;
	const res = view.resolution as BoothDeckResolution;
	return _lookAt(track.title, res.state, res.stable_id, res.reason ?? res.state);
}

/** The transfer slice's two mirror deps (S5 transfers in the ENGINE; S2c wires the page to it):
 * `describeTrack` asks this laptop's engine for its own track's wire descriptor
 * (`GET /api/v1/b2b/booth/describe/{id}`); `resolveLoad` waits until the committed track is `local`,
 * `owned` or `ready` and returns that stable_id, from the engine's `decks` push (B2BBOOTH-113) when
 * given, with a slow safety poll of `GET /api/v1/b2b/booth/transfer`; `failed` rejects with the
 * engine's reason, and so does the timeout. */
export function boothTransferDeps(
	options: BoothTransferDepsOptions = {}
): Pick<BoothMirrorDeps, 'describeTrack' | 'resolveLoad'> {
	const base = `${options.base ?? API_BASE}${BOOTH_PATH}`;
	const send = options.fetch ?? fetch;
	const sleep =
		options.sleep ?? ((ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms)));
	const nowMs = options.nowMs ?? (() => performance.now());
	const source = options.decks;

	const polledLook = async (track: BoothTrack): Promise<ResolveLook | null> => {
		const status = (await _getJson(send, `${base}/transfer`, `resolve ${track.title}`)) as {
			tracks: TransferTrack[];
		};
		const job = status.tracks.find((t) => _sameTrack(t, track));
		if (job === undefined) return null;
		const reason =
			job.state === 'receiving'
				? `receiving ${job.percent}%`
				: job.state === 'failed'
					? `${job.reason ?? 'failed'} ${job.error ?? ''}`.trim()
					: job.state;
		return _lookAt(track.title, job.state, job.stable_id, reason);
	};

	/** Resolves 'push' on the next decks push, or 'poll' when the safety poll is due. */
	const nextWake = (): { wake: Promise<'push' | 'poll'>; stop: () => void } => {
		let stop = (): void => {};
		const pushed =
			source === undefined
				? null
				: new Promise<'push'>((resolve) => (stop = source.onDecks(() => resolve('push'))));
		const polled = sleep(BOOTH_RESOLVE_SAFETY_POLL_MS).then(() => 'poll' as const);
		return { wake: pushed === null ? polled : Promise.race([pushed, polled]), stop: () => stop() };
	};

	return {
		describeTrack: async (stableId: string): Promise<BoothTrack> =>
			(await _getJson(
				send,
				`${base}/describe/${encodeURIComponent(stableId)}`,
				`describe ${stableId}`
			)) as BoothTrack,
		resolveLoad: async (track: BoothTrack): Promise<string> => {
			const deadline = nowMs() + BOOTH_RESOLVE_TIMEOUT_MS;
			let last = 'not seen by the transfer yet';
			let woke: 'start' | 'push' | 'poll' = 'start';
			for (;;) {
				const pushed = source === undefined ? null : _pushedLook(source.decks(), track);
				// The engine is asked only on the first look when the push names nothing yet, or when the
				// safety poll is due and the push has not settled it.
				const ask =
					pushed?.kind !== 'ready' &&
					pushed?.kind !== 'failed' &&
					(woke === 'poll' || (woke === 'start' && pushed === null));
				const look = (ask ? await polledLook(track) : null) ?? pushed;
				if (look !== null) {
					if (look.kind === 'ready') return look.stableId;
					if (look.kind === 'failed') throw new Error(`resolve ${track.title}: ${look.reason}`);
					last = look.last;
				}
				if (nowMs() >= deadline)
					throw new Error(
						`resolve ${track.title}: not found after ${BOOTH_RESOLVE_TIMEOUT_MS / 1000} s (last: ${last})`
					);
				const { wake, stop } = nextWake();
				woke = await wake;
				stop();
			}
		}
	};
}

export interface BoothWireOptions {
	linkNowUs(): number | null;
	/** Defaults are the page's: the store singleton and the real mirror module. Tests pass both. */
	store?: BoothFeedStore & Pick<BoothStore, 'watch'>;
	loadMirror?: () => Promise<{
		install(feed: BoothMirrorFeed, linkNowUs: () => number | null): BoothMirrorHandle;
	}>;
	/** B2BBOOTH-122: run once per install (default: the deck layout to MORE, all four decks shown). */
	showFourDecks?: () => Promise<void>;
}

/** B2BBOOTH-122: the four-deck view. Imported on demand so the wire's unit tests stay free of prefs'
 * storage, and the lazy booth chunk adds no static edge to the prefs module. */
async function _showFourDecks(): Promise<void> {
	const prefs = await import('$lib/rb/prefs.svelte');
	if (prefs.uiPrefs.deck_layout !== 'more') prefs.setDeckLayoutMode('more');
}

export interface BoothWire {
	stop(): void;
	/** For an agent: whether the mirror is installed right now. */
	installed(): boolean;
	/** Resolves once any mirror load in flight has settled. */
	settled(): Promise<void>;
}

/** The real mirror, loaded on first live; its resolver follows `decks`, the engine's decks push. */
export async function loadPageMirror(
	decks?: BoothDecksSource
): Promise<{ install(feed: BoothMirrorFeed, linkNowUs: () => number | null): BoothMirrorHandle }> {
	const mirror = await import('./booth-mirror.svelte');
	return {
		install: (feed, linkNowUs) =>
			mirror.installBoothMirror(feed, {
				...mirror.engineBoothMirrorDeps(linkNowUs),
				...boothTransferDeps(decks === undefined ? {} : { decks })
			})
	};
}

export function startBoothWire(options: BoothWireOptions): BoothWire {
	const store = options.store ?? boothStore({ clock: options.linkNowUs });
	const loadMirror = options.loadMirror ?? (() => loadPageMirror(boothDecksSource(store)));
	const showFourDecks = options.showFourDecks ?? _showFourDecks;
	const { feed, close } = boothMirrorFeed(store);
	let handle: BoothMirrorHandle | null = null;
	let loading: Promise<void> | null = null;
	let stopped = false;
	/** A load or install that threw is not retried until the booth leaves live (no retry loop). */
	let failed = false;

	const live = (): boolean => store.view.state === 'live' || store.view.state === 'degraded';

	const sync = (): void => {
		if (stopped) return;
		if (!live()) failed = false;
		if (live() && handle === null && loading === null && !failed) {
			loading = loadMirror()
				.then((mirror) => {
					if (!stopped && live() && handle === null) {
						handle = mirror.install(feed, options.linkNowUs);
						showFourDecks().catch((error: unknown) =>
							console.error('[booth-wire] could not show the four-deck view', error)
						);
					}
				})
				.catch((error: unknown) => {
					failed = true;
					console.error(
						'[booth-wire] the mirror failed to load or install; not retried until the booth leaves live',
						error
					);
				})
				.finally(() => {
					loading = null;
					sync(); // the state may have moved while loading
				});
		} else if (!live() && handle !== null) {
			handle.uninstall();
			handle = null;
		}
	};

	const unsubscribe = store.subscribe((event) => {
		if (event.type === 'state' || event.type === 'epoch') sync();
	});
	const unwatch = store.watch();
	sync();

	return {
		stop() {
			stopped = true;
			unsubscribe();
			close();
			unwatch();
			handle?.uninstall();
			handle = null;
		},
		installed: () => handle !== null,
		async settled() {
			while (loading !== null) await loading;
		}
	};
}
