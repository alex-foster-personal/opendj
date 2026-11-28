/**
 * B2BMCAST-04: GET /api/v1/b2b/multicast, whether the network blocks the UDP multicast
 * Ableton Link and Nearby need. Lives beside the lazily loaded panel, not in $lib/api,
 * so the top bar's first paint does not carry it.
 */
import type { components } from '$lib/api-types';
import { api, unwrap } from '$lib/api/rb-http';

export type B2bMulticast = components['schemas']['B2bMulticastOut'];

export async function getB2bMulticast(): Promise<B2bMulticast> {
	return unwrap(api.GET('/api/v1/b2b/multicast'));
}
