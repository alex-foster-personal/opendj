import { isReplayBuild } from '$lib/odj/odj-mode';

/** Pre-render the hosted watch entry when the bundle is replay-only (issue #11694). */
export const prerender = isReplayBuild();
