import { isReplayBuild } from '$lib/odj/odj-mode';

/** SETREC-17116: pre-render the embeddable replay in the static replay build only. */
export const prerender = isReplayBuild();
