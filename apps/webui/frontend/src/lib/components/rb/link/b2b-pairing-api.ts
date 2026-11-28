/**
 * B2BPAIR-01..03: the pairing card's calls, the same routes the `b2b_*` MCP tools and
 * `opendj b2b_pair` use. Lives beside the lazily loaded panel, not in $lib/api.
 */
import type { components } from '$lib/api-types';
import { api, unwrap } from '$lib/api/rb-http';

export type B2bPairing = components['schemas']['B2bPairingOut'];
export type B2bInvite = components['schemas']['B2bInviteOut'];

export async function getPairing(): Promise<B2bPairing> {
	return unwrap(api.GET('/api/v1/b2b/pairing'));
}

export async function createInvite(): Promise<B2bInvite> {
	return unwrap(api.POST('/api/v1/b2b/invite'));
}

export async function cancelInvite(): Promise<B2bPairing> {
	return unwrap(api.DELETE('/api/v1/b2b/invite'));
}

export async function acceptInvite(code: string): Promise<B2bPairing> {
	return unwrap(api.POST('/api/v1/b2b/accept', { body: { code } }));
}

export async function forgetPairing(): Promise<B2bPairing> {
	return unwrap(api.DELETE('/api/v1/b2b/pairing'));
}
