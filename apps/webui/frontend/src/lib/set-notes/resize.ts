/**
 * SETNOTE-16256: resizing the Set notes pad from any edge or corner.
 *
 * Pure geometry, so the pad's pointer handlers and the tests share one rule: the
 * dragged edges follow the pointer, the opposite edges stay put, the pad keeps its
 * minimum size and stays inside the window.
 */
export type PadEdge = 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw';
export type PadBox = { x: number; y: number; w: number; h: number };
export type PadLimits = { viewportW: number; viewportH: number; minW: number; minH: number };

export const PAD_EDGES: readonly PadEdge[] = ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw'];

/** The box after dragging `edge` of `start` by (dx, dy). */
export function resizePadBox(
	start: PadBox,
	edge: PadEdge,
	dx: number,
	dy: number,
	limits: PadLimits
): PadBox {
	const minW = Math.min(limits.minW, limits.viewportW);
	const minH = Math.min(limits.minH, limits.viewportH);
	let { x, y, w, h } = start;
	const right = start.x + start.w;
	const bottom = start.y + start.h;
	if (edge.includes('e')) w = Math.min(Math.max(minW, start.w + dx), limits.viewportW - start.x);
	if (edge.includes('s')) h = Math.min(Math.max(minH, start.h + dy), limits.viewportH - start.y);
	if (edge.includes('w')) {
		x = Math.min(Math.max(0, start.x + dx), right - minW);
		w = right - x;
	}
	if (edge.includes('n')) {
		y = Math.min(Math.max(0, start.y + dy), bottom - minH);
		h = bottom - y;
	}
	return { x, y, w, h };
}
