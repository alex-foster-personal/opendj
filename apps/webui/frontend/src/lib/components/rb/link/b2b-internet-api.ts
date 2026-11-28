/**
 * B2BNET-02..05, 10..12: the "Pair over the internet" calls, the same routes `opendj b2b_internet`
 * uses. Lives beside the lazily loaded panel, not in $lib/api.
 */
import type { components } from '$lib/api-types';
import { api, unwrap } from '$lib/api/rb-http';

export type B2bInternet = components['schemas']['B2bInternetOut'];
export type B2bInternetInvite = components['schemas']['B2bInternetInviteOut'];

export async function getInternet(): Promise<B2bInternet> {
	return unwrap(api.GET('/api/v1/b2b/internet'));
}

export async function createInternetInvite(): Promise<B2bInternetInvite> {
	return unwrap(api.POST('/api/v1/b2b/internet/invite'));
}

export async function cancelInternetInvite(): Promise<B2bInternet> {
	return unwrap(api.DELETE('/api/v1/b2b/internet/invite'));
}

export async function acceptInternetCode(code: string): Promise<B2bInternet> {
	return unwrap(api.POST('/api/v1/b2b/internet/accept', { body: { code } }));
}

export async function forgetInternetPairing(): Promise<B2bInternet> {
	return unwrap(api.DELETE('/api/v1/b2b/internet/pairing'));
}
