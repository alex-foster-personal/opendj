/**
 * LINK-90 (mock v5 V3-2, M-70): this laptop's DJ name on B2B Link, live half.
 * The engine stores it (`GET/PUT/DELETE /api/v1/b2b/name`, the agent twin:
 * `opendj api PUT /api/v1/b2b/name --json '{"name": "Peter", "source": "typed"}'`)
 * and sends it to the other laptop as `machine` on every PEER answer and shout,
 * so faces, the people list, bubbles and the PEER label all read one value.
 *
 * First LINK press: a signed-in user's account name is saved without asking;
 * otherwise the panel shows the name box until a name is saved.
 */
import { API_BASE } from '$lib/api/base';
import { auth } from '$lib/auth.svelte';

export interface B2bNameAnswer {
	name: string;
	stored: string | null;
	source: 'env' | 'typed' | 'account' | 'hostname';
	needs_name: boolean;
	overridden_by_env: boolean;
}

export const b2bName = $state<{ answer: B2bNameAnswer | null; error: string | null }>({
	answer: null,
	error: null
});

/** The name to show for this laptop, null while none is set (the hostname is never shown). */
export function localDjName(): string | null {
	const answer = b2bName.answer;
	return answer === null || answer.needs_name ? null : answer.name;
}

async function _call(method: 'GET' | 'PUT' | 'DELETE', body?: unknown): Promise<B2bNameAnswer> {
	const init: RequestInit = { method };
	if (body !== undefined) {
		init.headers = { 'Content-Type': 'application/json' };
		init.body = JSON.stringify(body);
	}
	const response = await fetch(`${API_BASE}/api/v1/b2b/name`, init);
	if (!response.ok) {
		const text = await response.text();
		let message = text;
		try {
			const detail = JSON.parse(text)?.detail;
			message = typeof detail === 'string' ? detail : (detail?.message ?? text);
		} catch {
			// Not JSON: the raw text is the message.
		}
		throw new Error(`${method} /api/v1/b2b/name: HTTP ${response.status}: ${message}`);
	}
	const answer = (await response.json()) as B2bNameAnswer;
	b2bName.answer = answer;
	b2bName.error = null;
	return answer;
}

export async function refreshB2bName(): Promise<B2bNameAnswer> {
	return _call('GET');
}

export async function saveB2bName(
	name: string,
	source: 'typed' | 'account'
): Promise<B2bNameAnswer> {
	return _call('PUT', { name, source });
}

/**
 * The first LINK press: read the name; when none is set and someone is signed
 * in, save the account's name (never asked). Returns true when the panel still
 * has to ask for a name.
 */
export async function ensureB2bNameOnFirstUse(): Promise<boolean> {
	const answer = b2bName.answer ?? (await refreshB2bName());
	if (!answer.needs_name) return false;
	// The account's first name, without dots (a dotted name reads as a hostname to the engine).
	const first = (auth.user?.name?.trim().split(/\s+/)[0] ?? '').replace(/\./g, '').slice(0, 32);
	if (first === '') return true;
	await saveB2bName(first, 'account');
	return false;
}
