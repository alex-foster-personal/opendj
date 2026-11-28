/**
 * B2BNEAR-02..04: the Nearby list's and the Accept prompt's calls, the same routes as
 * `opendj b2b_nearby` and the `b2b_nearby_*` MCP tools.
 */
import type { components } from '$lib/api-types';
import { api, unwrap } from '$lib/api/rb-http';

export type B2bNearby = components['schemas']['B2bNearbyOut'];
export type B2bNearbyPeer = components['schemas']['B2bNearbyPeerOut'];
export type B2bIncomingList = components['schemas']['B2bIncomingListOut'];
export type B2bIncoming = components['schemas']['B2bIncomingOut'];
export type B2bPairingStatus = components['schemas']['B2bPairingOut'];

export async function getNearby(): Promise<B2bNearby> {
	return unwrap(api.GET('/api/v1/b2b/nearby'));
}

export async function setAccepting(accepting: boolean): Promise<B2bNearby> {
	return unwrap(api.PUT('/api/v1/b2b/nearby/settings', { body: { accepting } }));
}

export async function askToB2b(id: string): Promise<B2bNearby> {
	return unwrap(api.POST('/api/v1/b2b/nearby/request', { body: { id } }));
}

export async function cancelAsk(): Promise<B2bNearby> {
	return unwrap(api.DELETE('/api/v1/b2b/nearby/request'));
}

export async function getIncoming(): Promise<B2bIncomingList> {
	return unwrap(api.GET('/api/v1/b2b/nearby/requests'));
}

export async function acceptRequest(requestId: string): Promise<B2bPairingStatus> {
	return unwrap(
		api.POST('/api/v1/b2b/nearby/requests/{request_id}/accept', {
			params: { path: { request_id: requestId } }
		})
	);
}

export async function declineRequest(
	requestId: string
): Promise<components['schemas']['B2bDeclineOut']> {
	return unwrap(
		api.POST('/api/v1/b2b/nearby/requests/{request_id}/decline', {
			params: { path: { request_id: requestId } }
		})
	);
}

export async function reconnectPartner(id: string): Promise<B2bPairingStatus> {
	return unwrap(api.POST('/api/v1/b2b/nearby/reconnect', { body: { id } }));
}
