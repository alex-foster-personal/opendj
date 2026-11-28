/** OJ sidebar toggle rules (#9477): when the top bar's OJ button shows, and whether the panel may slide in. */
import { ojMotionPolicy } from '$lib/components/assistant/oj-motion-policy';
import type { OjView } from './oj-view';

/** The OJ button shows whenever the sidebar flag is on, configured or not (NEWUSER #16209): unconfigured, OJ opens on his keyless notice. */
export function ojTopBarButtonVisible(flagEnabled: boolean): boolean {
	return flagEnabled;
}

export interface OjSidebarMotionInput {
	anyDeckPlaying: boolean;
	performanceVisible: boolean;
	reducedMotion: boolean;
}

/** The panel animates open only when ojMotionPolicy allows animated fill: never while a deck plays on /performance, never under reduced motion. */
export function ojSidebarAnimates(input: OjSidebarMotionInput): boolean {
	return ojMotionPolicy({ ...input, streaming: false }).fillMode === 'animated';
}

/**
 * OJ-16466: what OJ shrinks to when the DJ presses somewhere outside him. Only the undocked side
 * panel shrinks, to the popover: a docked panel is pinned beside the page on purpose, and the
 * popover and icon are already small. `inside` covers OJ himself and his own openers.
 */
export function ojClickAwayView(view: OjView, docked: boolean, inside: boolean): OjView | null {
	if (inside || docked || view !== 'panel') return null;
	return 'popover';
}

/** Presses on these keep the panel open: the top bar's OJ button and the edge tab toggle it. */
export const OJ_KEEPS_PANEL_SELECTOR = '[data-testid="oj-topbar-button"], .assistant-tab';
