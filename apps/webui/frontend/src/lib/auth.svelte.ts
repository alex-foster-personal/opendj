/** Google sign-in state for the user bauble.
 *
 * Thin client over the daemon's /api/v1/auth/* endpoints. The session lives
 * in an httpOnly cookie the daemon sets, so there is no token to hold here
 * and nothing to persist in localStorage -- `refreshUser` asks the daemon
 * who we are and that is the only source of truth. Each browser profile
 * keeps its own cookie jar, so a second Chrome profile or Safari must sign
 * in separately even on the same machine.
 *
 * `credentials: 'same-origin'` is explicit rather than relying on the fetch
 * default: in dev the SPA and the API share an origin only because Vite
 * proxies /api, and being explicit keeps that working if the base ever
 * moves.
 */
import { API_BASE } from './api';
import { markLoginNavigate, markLoginSubmit } from './client-telemetry';

export interface AuthUser {
	google_sub: string;
	email: string;
	name: string | null;
	avatar_url: string | null;
	created_at: string;
}

export interface LoginStart {
	authorization_url: string;
	state: string;
	redirect_uri: string;
	/** Only for a `handoff` login (desktop shell): the claim's second half, never put in a URL. */
	claim_secret?: string | null;
}

/** What one `POST /api/v1/auth/claim` said: the cookie landed, not yet, or never. */
export type ClaimResult = 'claimed' | 'pending' | 'refused';

/** `user` is null when signed out. `error` holds the last failure, if any. */
export const auth = $state<{
	user: AuthUser | null;
	loading: boolean;
	error: string | null;
}>({ user: null, loading: true, error: null });

async function authFetch(path: string, init: RequestInit = {}): Promise<Response> {
	return fetch(`${API_BASE}${path}`, {
		...init,
		credentials: 'same-origin',
		headers: { Accept: 'application/json', 'Content-Type': 'application/json', ...(init.headers || {}) }
	});
}

/** Read the daemon's error envelope, which is always {detail: {code, message}}. */
async function errorMessage(response: Response, fallback: string): Promise<string> {
	try {
		const body = await response.json();
		const detail = body?.detail;
		if (typeof detail === 'string') return detail;
		if (detail?.message) return String(detail.message);
	} catch {
		// Body was not JSON. Fall through to the caller's wording rather
		// than surfacing a parse error the user cannot act on.
	}
	return fallback;
}

/** Ask the daemon who is signed in. Signed-out is identity, not a failure. */
export async function refreshUser(): Promise<void> {
	auth.loading = true;
	try {
		const response = await authFetch('/api/v1/auth/me');
		if (response.status === 401) {
			// Older daemons and e2e stubs may still answer 401; treat as signed out.
			auth.user = null;
			auth.error = null;
			return;
		}
		if (!response.ok) {
			auth.user = null;
			auth.error = await errorMessage(response, `sign-in check failed (${response.status})`);
			return;
		}
		const body = (await response.json()) as {
			signed_in?: boolean;
			user?: AuthUser | null;
		};
		if (body.signed_in === false || body.user == null) {
			auth.user = null;
			auth.error = null;
			return;
		}
		auth.user = body.user as AuthUser;
		auth.error = null;
	} catch (exc) {
		auth.user = null;
		auth.error = exc instanceof Error ? exc.message : 'daemon unreachable';
	} finally {
		auth.loading = false;
	}
}

/**
 * Start Google sign-in and hand back the consent URL.
 *
 * Navigation is the caller's job so the click that opens Google's consent
 * screen stays inside the user gesture that triggered it. Throws on failure
 * -- a 503 here means the daemon has no OAuth client configured, and its
 * message is the provisioning runbook.
 */
export async function startLogin(options: { handoff?: boolean } = {}): Promise<LoginStart> {
	markLoginSubmit();
	const response = await authFetch('/api/v1/auth/login', {
		method: 'POST',
		body: JSON.stringify({
			origin: window.location.origin,
			return_to: window.location.pathname,
			...(options.handoff === true ? { handoff: true } : {})
		})
	});
	if (!response.ok) {
		throw new Error(await errorMessage(response, `could not start sign-in (${response.status})`));
	}
	const payload = (await response.json()) as LoginStart;
	markLoginNavigate();
	return payload;
}

/**
 * Desktop handoff (#14907): claim the session a system-browser consent
 * finished. The daemon sets the httpOnly cookie on this response; nothing
 * here reads or stores a token. 202 is "not yet", 404/409/410 are final, and
 * anything else (a 5xx, the engine restarting) is retried by the next poll.
 */
export async function claimLogin(state: string, claimSecret: string): Promise<ClaimResult> {
	let response: Response;
	try {
		response = await authFetch('/api/v1/auth/claim', {
			method: 'POST',
			body: JSON.stringify({ state, claim_secret: claimSecret })
		});
	} catch {
		return 'pending';
	}
	if (response.status === 200) return 'claimed';
	if (response.status === 404 || response.status === 409 || response.status === 410) return 'refused';
	return 'pending';
}

/**
 * Read and strip an auth error query param left by the OAuth callback redirect.
 *
 * Returns the decoded message when present, otherwise null. Does not touch
 * auth.user; the caller decides how to surface the error (toast, etc.).
 */
export function consumeAuthErrorFromLocation(): string | null {
	const params = new URLSearchParams(window.location.search);
	const message = params.get('opendj_auth_error');
	if (!message) return null;
	params.delete('opendj_auth_error');
	const query = params.toString();
	const nextUrl =
		window.location.pathname +
		(query ? `?${query}` : '') +
		(window.location.hash || '');
	window.history.replaceState(window.history.state, '', nextUrl);
	return message;
}

/** Drop the session server-side, then clear it locally. */
export async function logout(): Promise<void> {
	const response = await authFetch('/api/v1/auth/logout', { method: 'POST' });
	if (!response.ok) {
		throw new Error(await errorMessage(response, `sign-out failed (${response.status})`));
	}
	auth.user = null;
	auth.error = null;
}
