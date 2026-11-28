/**
 * MULTITAB: a follower tab (another tab holds the /performance leader lock) never
 * writes Link or continuity state; only the leader tab speaks for this laptop.
 * Reads main's tab leadership (`tab-leadership.svelte.ts`).
 */
import { tabLeadershipView } from '$lib/rb/tab-leadership.svelte';

/** True while another tab leads: this tab's Link writes are held. */
export function tabWritesHeld(): boolean {
	return tabLeadershipView.current.role === 'follower';
}
