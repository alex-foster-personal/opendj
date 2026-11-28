/**
 * The SoundCloud tab over HTTP (SC-16800): the user's own tracks, by the API when he is
 * signed in, else read from the app's SoundCloud window (the browser path).
 *
 * Routes: `apps/webui/server/routes/soundcloud.py` (`/api/v1/soundcloud/*`) and
 * `apps/webui/server/shell_soundcloud_browser.py` (`/api/v1/shell/soundcloud-browser`).
 * Agents reach the same through OJ's `soundcloud_*` tools and `opendj api`. Pure: no
 * Svelte, no DOM; every failure throws with the server's reason, never an empty list.
 */
import { API_BASE } from '$lib/api/base';
import { apiErrorFrom } from '$lib/api/errors';

export interface SoundcloudStatus {
	configured: boolean;
	missing: string[];
	signed_in: boolean;
	username: string | null;
	permalink_url: string | null;
	redirect_uri: string | null;
	registration_url: string;
}

export interface SoundcloudTrackRow {
	id: string | null;
	title: string;
	permalink_url: string;
	playback_count: number | null;
	favoritings_count: number | null;
	created_at: string | null;
	sharing: string | null;
}

export interface SoundcloudTracks {
	source: 'api' | 'browser';
	tracks: SoundcloudTrackRow[];
	more: boolean;
}

/** What the tab should show for a status: the API list, or why not and what to press. */
export type SoundcloudMode =
	| { kind: 'api' }
	| { kind: 'sign-in'; who: null }
	| { kind: 'set-up'; missing: string[]; registrationUrl: string };

const BASE = `${API_BASE}/api/v1/soundcloud`;
const BROWSER = `${API_BASE}/api/v1/shell/soundcloud-browser`;
export const TRACKS_LIMIT = 50;
const STEP_POLL_MS = 250;
const STEP_TIMEOUT_MS = 60_000;

async function readJson<T>(response: Response): Promise<T> {
	if (!response.ok) throw await apiErrorFrom(response);
	return (await response.json()) as T;
}

export function modeFor(status: SoundcloudStatus): SoundcloudMode {
	if (!status.configured) {
		return { kind: 'set-up', missing: status.missing, registrationUrl: status.registration_url };
	}
	return status.signed_in ? { kind: 'api' } : { kind: 'sign-in', who: null };
}

/** GET /soundcloud/status. */
export async function fetchSoundcloudStatus(
	fetchImpl: typeof fetch = fetch
): Promise<SoundcloudStatus> {
	return readJson(await fetchImpl(`${BASE}/status`));
}

/** POST /soundcloud/sign-in: SoundCloud's own page opens in the system browser. */
export async function startSoundcloudSignIn(
	fetchImpl: typeof fetch = fetch
): Promise<{ authorize_url: string; opened: boolean }> {
	return readJson(
		await fetchImpl(`${BASE}/sign-in`, {
			method: 'POST',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ open_browser: true })
		})
	);
}

type ApiTrack = Omit<SoundcloudTrackRow, 'id'> & { id: string };

/** GET /soundcloud/tracks: newest first, links and play counts. */
export async function fetchApiTracks(fetchImpl: typeof fetch = fetch): Promise<SoundcloudTracks> {
	const body = await readJson<{ source: 'api'; tracks: ApiTrack[]; next_href: string | null }>(
		await fetchImpl(`${BASE}/tracks?limit=${TRACKS_LIMIT}`)
	);
	return { source: 'api', tracks: body.tracks, more: body.next_href !== null };
}

type BrowserRow = {
	title: string;
	permalink_url: string;
	playback_count: number | null;
	private: boolean;
};

/** Rows the SoundCloud window read from /you/tracks, in the tab's shape. */
export function rowsFromBrowser(rows: BrowserRow[]): SoundcloudTrackRow[] {
	return rows.map((row) => ({
		id: null,
		title: row.title,
		permalink_url: row.permalink_url,
		playback_count: row.playback_count,
		favoritings_count: null,
		created_at: null,
		sharing: row.private ? 'private' : 'public'
	}));
}

const sleep = (ms: number): Promise<void> => new Promise((resolve) => setTimeout(resolve, ms));

/** One read_tracks step in the SoundCloud window, polled until it answers. */
export async function fetchBrowserTracks(
	fetchImpl: typeof fetch = fetch,
	wait: (ms: number) => Promise<void> = sleep,
	now: () => number = Date.now
): Promise<SoundcloudTracks> {
	const accepted = await readJson<{ command_id: string }>(
		await fetchImpl(BROWSER, {
			method: 'POST',
			headers: { 'content-type': 'application/json' },
			body: JSON.stringify({ op: 'read_tracks' })
		})
	);
	const deadline = now() + STEP_TIMEOUT_MS;
	for (;;) {
		const status = await readJson<{
			state: 'pending' | 'claimed' | 'succeeded' | 'failed';
			error: string | null;
			browser: { rows?: BrowserRow[] } | null;
		}>(await fetchImpl(`${BROWSER}/${encodeURIComponent(accepted.command_id)}`));
		if (status.state === 'succeeded') {
			return {
				source: 'browser',
				tracks: rowsFromBrowser(status.browser?.rows ?? []),
				more: false
			};
		}
		if (status.state === 'failed')
			throw new Error(`SoundCloud window: ${status.error ?? 'refused'}`);
		if (now() > deadline) throw new Error('the SoundCloud window gave no answer within 60 s');
		await wait(STEP_POLL_MS);
	}
}

/** `1234` -> `1.2K`; an unknown count reads `-`. */
export function playsLabel(count: number | null): string {
	if (count === null) return '-';
	if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M`;
	if (count >= 1_000) return `${(count / 1_000).toFixed(1)}K`;
	return String(count);
}
