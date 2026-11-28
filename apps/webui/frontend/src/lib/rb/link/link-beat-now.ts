/**
 * The Link session beat for "now" on the page clock (performance.now() ms),
 * shared by the B2B panel's phase meter, the sync lane, the deck badges and
 * the agent mirror so all four agree on one projection of the store's beat.
 */
import { linkSession } from './link-session-state.svelte';
import { createBeatSampler, sampleBeatNow } from './link-view';

const _sampler = createBeatSampler();

export function linkBeatNow(nowMs: number): number | null {
	if (!linkSession.connected) return null;
	return sampleBeatNow(_sampler, linkSession.beat, linkSession.bpm, nowMs);
}
