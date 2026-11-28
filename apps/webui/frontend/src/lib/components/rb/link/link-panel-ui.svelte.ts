import type { LinkPanelTab } from './link-tabs';

/**
 * LINK-33: the B2B Link panel's UI state, shared by the LINK button (which opens
 * it), the top bar (which hides the LINK hover explainer while it is open) and
 * the panel (which is dragged by its header). In memory only: a reload resets
 * the panel to closed and to its spot under the LINK button (never persisted).
 * B2BNEAR-01: `tab` is the tab picked while the panel is open (a click, or the agent hook
 * `window.musicDjToolsB2b.showTab`); null = the default by state. The last-used tab per
 * machine lives in localStorage (`link-tabs.ts`), not here.
 */
export const linkPanelUi = $state<{
	open: boolean;
	dragged: { x: number; y: number } | null;
	tab: LinkPanelTab | null;
}>({
	open: false,
	dragged: null,
	tab: null
});
