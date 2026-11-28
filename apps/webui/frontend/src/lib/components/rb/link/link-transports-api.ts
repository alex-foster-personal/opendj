/**
 * LINK-32: GET /api/v1/link/transports, the panel's list of possible Link paths
 * (cached server-side). Lives beside the lazily loaded panel, not in $lib/api,
 * so the top bar's first paint does not carry it.
 */
import type { components } from '$lib/api-types';
import { api, unwrap } from '$lib/api/rb-http';

export type LinkTransports = components['schemas']['LinkTransportsOut'];

export async function getLinkTransports(): Promise<LinkTransports> {
	return unwrap(api.GET('/api/v1/link/transports'));
}
