/**
 * B2BRELAY-04/08: GET /api/v1/link/relay, read by the panel's "Link relay engaged" line.
 * Lives beside the lazily loaded panel, not in $lib/api.
 */
import type { components } from '$lib/api-types';
import { api, unwrap } from '$lib/api/rb-http';

export type LinkRelay = components['schemas']['LinkRelayOut'];

export async function getLinkRelay(): Promise<LinkRelay> {
	return unwrap(api.GET('/api/v1/link/relay'));
}
