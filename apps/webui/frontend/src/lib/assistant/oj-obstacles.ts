/**
 * What OJ must never cover by default (OJ-MON16): every deck's transport (play and cue), the
 * crossfader, the master level meter, the feedback dock's buttons and the edge sampler toggle, read from the page as
 * it is when a default place is chosen, so MORE, LESS and any later layout are measured, not
 * assumed. Selectors measured on the performance view at 1280 x 800 (Mon 16 Nov 2026).
 */
import { asColumns, type OjRect, type OjViewport } from './oj-place';

/** Layout controls: they move between MORE and LESS, so their whole column is kept clear. */
export const OJ_LAYOUT_OBSTACLES: readonly string[] = Object.freeze([
	'[data-testid^="play-deck-"]',
	'[data-testid^="cue-deck-"]',
	'[aria-label="crossfader"]'
]);

/** Fixed chrome: kept clear where it is. */
export const OJ_FIXED_OBSTACLES: readonly string[] = Object.freeze([
	'.rb-master-level-meter',
	'.fb-dock-actions button',
	'[data-testid="edge-sampler-toggle"]'
]);

export const OJ_TOPBAR_SELECTOR = '.rb-topbar';

function visibleRects(root: ParentNode, selectors: readonly string[]): OjRect[] {
	const rects: OjRect[] = [];
	for (const element of root.querySelectorAll(selectors.join(', '))) {
		const box = element.getBoundingClientRect();
		if (box.width > 0 && box.height > 0)
			rects.push({ x: box.left, y: box.top, w: box.width, h: box.height });
	}
	return rects;
}

/** What a default place must not cover: fixed chrome as drawn, layout controls as whole columns. */
export function measureOjObstacles(root: ParentNode, viewport: OjViewport): OjRect[] {
	return [
		...visibleRects(root, OJ_FIXED_OBSTACLES),
		...asColumns(visibleRects(root, OJ_LAYOUT_OBSTACLES), viewport)
	];
}
