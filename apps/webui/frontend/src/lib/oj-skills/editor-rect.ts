/**
 * OJ-SKILLS editor size and place: tall by default (80 percent of the screen height), resized by
 * dragging any side or corner, moved by its header, and remembered per form (window, sheet).
 * Pure apart from the two storage helpers, so the drag maths is unit tested.
 */

export interface EditorRect {
	x: number;
	y: number;
	width: number;
	height: number;
}

export interface Viewport {
	width: number;
	height: number;
}

export type EditorForm = 'window' | 'sheet';

/** n, s, e, w, the four corners, or `move` for a header drag. */
export type DragEdge = 'n' | 's' | 'e' | 'w' | 'ne' | 'nw' | 'se' | 'sw' | 'move';

export const DRAG_EDGES: readonly Exclude<DragEdge, 'move'>[] = [
	'n',
	's',
	'e',
	'w',
	'ne',
	'nw',
	'se',
	'sw'
];
export const MIN_WIDTH = 520;
export const MIN_HEIGHT = 360;
export const DEFAULT_HEIGHT_SHARE = 0.8;
export const SHEET_WIDTH_SHARE = 0.7;
export const WINDOW_WIDTH = 1120;

export const rectStorageKey = (form: EditorForm): string => `opendj.oj-skills.${form}-rect`;

/** The sheet's first place: the right 70 percent, 80 percent tall, centred vertically. */
export function defaultSheetRect(v: Viewport): EditorRect {
	const width = Math.max(Math.min(MIN_WIDTH, v.width), Math.round(v.width * SHEET_WIDTH_SHARE));
	const height = Math.max(
		Math.min(MIN_HEIGHT, v.height),
		Math.round(v.height * DEFAULT_HEIGHT_SHARE)
	);
	return { x: v.width - width, y: Math.round((v.height - height) / 2), width, height };
}

/** The pop-out's first size: 1120 wide, 80 percent of the screen tall, centred. */
export function defaultWindowRect(screen: Viewport): EditorRect {
	const width = Math.min(WINDOW_WIDTH, screen.width);
	const height = Math.round(screen.height * DEFAULT_HEIGHT_SHARE);
	return {
		x: Math.round((screen.width - width) / 2),
		y: Math.round((screen.height - height) / 2),
		width,
		height
	};
}

/** Keep the whole rect on screen and at least the minimum size (or the screen, if smaller). */
export function clampRect(r: EditorRect, v: Viewport): EditorRect {
	const width = Math.min(Math.max(r.width, Math.min(MIN_WIDTH, v.width)), v.width);
	const height = Math.min(Math.max(r.height, Math.min(MIN_HEIGHT, v.height)), v.height);
	const x = Math.min(Math.max(r.x, 0), v.width - width);
	const y = Math.min(Math.max(r.y, 0), v.height - height);
	return { x, y, width, height };
}

/** The rect after dragging `edge` by (dx, dy) from where the drag started. */
export function dragRect(
	start: EditorRect,
	edge: DragEdge,
	dx: number,
	dy: number,
	v: Viewport
): EditorRect {
	if (edge === 'move') return clampRect({ ...start, x: start.x + dx, y: start.y + dy }, v);
	let { x, y, width, height } = start;
	const right = x + width;
	const bottom = y + height;
	if (edge.includes('e')) width = Math.min(Math.max(width + dx, MIN_WIDTH), v.width - x);
	if (edge.includes('s')) height = Math.min(Math.max(height + dy, MIN_HEIGHT), v.height - y);
	if (edge.includes('w')) {
		x = Math.min(Math.max(x + dx, 0), right - MIN_WIDTH);
		width = right - x;
	}
	if (edge.includes('n')) {
		y = Math.min(Math.max(y + dy, 0), bottom - MIN_HEIGHT);
		height = bottom - y;
	}
	return { x, y, width, height };
}

export function parseRect(text: string | null): EditorRect | null {
	if (text === null) return null;
	try {
		const r = JSON.parse(text) as Partial<EditorRect>;
		const ok = [r.x, r.y, r.width, r.height].every(
			(n) => typeof n === 'number' && Number.isFinite(n)
		);
		return ok ? (r as EditorRect) : null;
	} catch {
		return null;
	}
}

export function loadRect(form: EditorForm): EditorRect | null {
	return parseRect(localStorage.getItem(rectStorageKey(form)));
}

export function saveRect(form: EditorForm, r: EditorRect): void {
	localStorage.setItem(rectStorageKey(form), JSON.stringify(r));
}

/** window.open features for the pop-out at its remembered (or default) size and place. */
export function windowFeatures(r: EditorRect): string {
	return `popup,width=${r.width},height=${r.height},left=${r.x},top=${r.y}`;
}
