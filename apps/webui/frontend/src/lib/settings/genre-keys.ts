/**
 * Settings > Genres provider keys panel model (#15788, parent #15784, GENRE-09
 * item 1 of #10668): a pure view model for the panel where a packaged-app user
 * types their own genre provider key, sees whether each key is set and from
 * where, and saves or clears it.
 *
 * Rows come from the `GET /api/v1/genres/keys` body (#15786) and are built only
 * from each key's name and source, so no key value can ever reach row text.
 * A key the engine's environment sets cannot be saved or cleared here (the
 * environment wins); a missing key cannot be cleared.
 *
 * Save and Clear take `fetch` injected and resolve to the sentence the user
 * reads. A blank Save is refused before any request; a typed value is sent as
 * entered (not trimmed), since the server stores it verbatim. A network
 * failure rejects (fail fast).
 */

export type GenreKeySource = 'keychain' | 'env' | 'missing';

export interface GenreKeyEntry {
	name: string;
	configured: boolean;
	source: GenreKeySource;
}

export interface GenreKeysListBody {
	keys: GenreKeyEntry[];
}

export interface GenreKeyRow {
	name: string;
	label: string;
	status: string;
	text: string;
	canSave: boolean;
	canClear: boolean;
}

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export const KEYS_PATH = '/api/v1/genres/keys';

const KEY_LABELS: Record<string, string> = {
	OPENROUTER_API_KEY: 'OpenRouter',
	SERPER_API_KEY: 'Serper'
};

const STATUS_BY_SOURCE: Record<GenreKeySource, string> = {
	keychain: 'Set in this app',
	env: "Set by the engine's environment",
	missing: 'Not set'
};

const ENV_SENTENCE = "This key is set by the engine's environment; change it there.";

//----- helpers

function _labelFor(name: string): string {
	const label = KEY_LABELS[name];
	if (label === undefined) throw new Error(`Unknown genre key ${name}`);
	return label;
}

function _statusFor(source: string): string {
	if (!Object.hasOwn(STATUS_BY_SOURCE, source))
		throw new Error(`Unknown genre key source ${source}`);
	return STATUS_BY_SOURCE[source as GenreKeySource];
}

function _keyPath(name: string): string {
	return `${KEYS_PATH}/${encodeURIComponent(name)}`;
}

async function _errorSentence(res: Response, name: string): Promise<string> {
	const body = (await res.json().catch(() => null)) as {
		detail?: { code?: string; message?: string };
	} | null;
	const code = body?.detail?.code;
	if (code === 'key_from_env') return ENV_SENTENCE;
	if (code === 'keystore_unavailable')
		return `The Keychain is unavailable: ${body?.detail?.message ?? ''}`;
	if (code === 'unknown_genre_key') return `Unknown genre key ${name}`;
	return `Request failed (${res.status})`;
}

async function _send(
	method: 'PUT' | 'DELETE',
	name: string,
	fetchImpl: FetchLike,
	doneSentence: string,
	body?: unknown
): Promise<string> {
	const init: RequestInit =
		body === undefined
			? { method }
			: { method, headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) };
	const res = await fetchImpl(_keyPath(name), init);
	return res.ok ? doneSentence : _errorSentence(res, name);
}

//----- model

/** One row per provider key, in list order: label, status sentence and what Save and Clear may do. */
export function genreKeyRows(listBody: GenreKeysListBody): GenreKeyRow[] {
	return listBody.keys.map(({ name, source }) => {
		const label = _labelFor(name);
		const status = _statusFor(source);
		return {
			name,
			label,
			status,
			text: `${label}: ${status}`,
			canSave: source !== 'env',
			canClear: source === 'keychain'
		};
	});
}

/** Save a typed key: refuses a blank value without a request, otherwise one PUT. */
export async function saveRequest(
	name: string,
	typed: string,
	fetchImpl: FetchLike
): Promise<string> {
	const label = _labelFor(name);
	if (typed.trim() === '') return 'Enter a key first';
	return _send('PUT', name, fetchImpl, `${label} key saved.`, { value: typed });
}

/** Clear a stored key with one DELETE. */
export async function clearRequest(name: string, fetchImpl: FetchLike): Promise<string> {
	const label = _labelFor(name);
	return _send('DELETE', name, fetchImpl, `${label} key cleared.`);
}
