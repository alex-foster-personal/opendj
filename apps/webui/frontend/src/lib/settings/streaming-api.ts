/** Typed HTTP for Settings > Streaming (issue #15401). Agents read the same routes. */

import { api, unwrap } from '$lib/api/client';
// The engine's advertised address (GET /api/v1/ui-url) the overlay URL is built from.
export { getUiUrl } from '$lib/api';
import type { StreamingConfig, StreamingConfigUpdate } from './streaming';

export async function getStreamingConfig(): Promise<StreamingConfig> {
	return unwrap(api.GET('/api/v1/now-playing/config'));
}

export async function putStreamingConfig(body: StreamingConfigUpdate): Promise<StreamingConfig> {
	return unwrap(api.PUT('/api/v1/now-playing/config', { body }));
}
