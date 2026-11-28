/**
 * Where OJ's floating icon and chat popover sit (OJ-MON16): pure geometry, no DOM, no runes.
 *
 * - Every place is kept inside the window with a margin, and below the top bar.
 * - A dropped icon or popover snaps to an edge when it lands within SNAP_PX of it.
 * - A default place is the clear spot nearest a preferred point: clear means it overlaps no
 *   obstacle (a deck transport, the crossfader, the master meter), measured from the page.
 */

export interface OjPoint {
	x: number;
	y: number;
}

export interface OjSize {
	w: number;
	h: number;
}

export interface OjRect extends OjPoint, OjSize {}

export interface OjViewport {
	w: number;
	h: number;
	/** Height of the top bar; nothing OJ draws goes above it. */
	top: number;
}

/** Gap between OJ and a window edge or an obstacle. */
export const OJ_EDGE_MARGIN_PX = 12;
/** A drop this close to an edge snaps to the margin. */
export const OJ_SNAP_PX = 28;
/** Scan step for a clear default place. */
export const OJ_SCAN_STEP_PX = 8;

export const OJ_ICON_SIZE: OjSize = Object.freeze({ w: 64, h: 64 });
export const OJ_POPOVER_SIZE: OjSize = Object.freeze({ w: 360, h: 480 });
/** Smallest popover a crowded layout may shrink it to before it accepts an overlap. */
export const OJ_POPOVER_MIN: OjSize = Object.freeze({ w: 320, h: 360 });

export function rectsOverlap(a: OjRect, b: OjRect): boolean {
	return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}

function clampRange(value: number, low: number, high: number): number {
	return high < low ? low : Math.min(high, Math.max(low, value));
}

/** The place `at` with `size`, moved the least distance to sit inside the window. */
export function clampIntoViewport(at: OjPoint, size: OjSize, viewport: OjViewport): OjPoint {
	const m = OJ_EDGE_MARGIN_PX;
	return {
		x: clampRange(at.x, m, viewport.w - size.w - m),
		y: clampRange(at.y, viewport.top + m, viewport.h - size.h - m)
	};
}

/** Clamp, then pull onto an edge's margin when the drop is within OJ_SNAP_PX of it. */
export function snapToEdges(at: OjPoint, size: OjSize, viewport: OjViewport): OjPoint {
	const m = OJ_EDGE_MARGIN_PX;
	const inside = clampIntoViewport(at, size, viewport);
	const left = m;
	const right = viewport.w - size.w - m;
	const top = viewport.top + m;
	const bottom = viewport.h - size.h - m;
	let { x, y } = inside;
	if (x - left <= OJ_SNAP_PX) x = left;
	else if (right - x <= OJ_SNAP_PX) x = right;
	if (y - top <= OJ_SNAP_PX) y = top;
	else if (bottom - y <= OJ_SNAP_PX) y = bottom;
	return clampIntoViewport({ x, y }, size, viewport);
}

function grown(rect: OjRect, by: number): OjRect {
	return { x: rect.x - by, y: rect.y - by, w: rect.w + 2 * by, h: rect.h + 2 * by };
}

/** The clear spot for `size` nearest `prefer` (its top-left), or null when none is clear. */
export function nearestClearPlace(
	size: OjSize,
	obstacles: readonly OjRect[],
	viewport: OjViewport,
	prefer: OjPoint
): OjPoint | null {
	const m = OJ_EDGE_MARGIN_PX;
	const padded = obstacles.map((rect) => grown(rect, m / 2));
	const xs: number[] = [];
	const ys: number[] = [];
	for (let x = m; x <= viewport.w - size.w - m; x += OJ_SCAN_STEP_PX) xs.push(x);
	for (let y = viewport.top + m; y <= viewport.h - size.h - m; y += OJ_SCAN_STEP_PX) ys.push(y);
	// The exact far edges, and flush against each obstacle, so a tight gap is always a candidate.
	xs.push(viewport.w - size.w - m);
	ys.push(viewport.h - size.h - m);
	for (const o of padded) {
		xs.push(Math.ceil(o.x + o.w), Math.floor(o.x - size.w));
		ys.push(Math.ceil(o.y + o.h), Math.floor(o.y - size.h));
	}
	const inX = (x: number) => x >= m && x <= viewport.w - size.w - m;
	const inY = (y: number) => y >= viewport.top + m && y <= viewport.h - size.h - m;
	xs.splice(0, xs.length, ...xs.filter(inX));
	ys.splice(0, ys.length, ...ys.filter(inY));
	let best: OjPoint | null = null;
	let bestDistance = Infinity;
	for (const x of xs) {
		for (const y of ys) {
			const rect = { x, y, ...size };
			if (padded.some((obstacle) => rectsOverlap(rect, obstacle))) continue;
			const distance = (x - prefer.x) ** 2 + (y - prefer.y) ** 2;
			if (distance < bestDistance) {
				best = { x, y };
				bestDistance = distance;
			}
		}
	}
	return best;
}

/**
 * Deck transports and the crossfader move up and down between layouts (MORE puts the
 * crossfader at the bottom, LESS mid-screen) but keep their columns, so a default place is
 * kept clear of their whole column: it then stays clear when the DJ switches layout.
 */
export function asColumns(rects: readonly OjRect[], viewport: OjViewport): OjRect[] {
	return rects.map((rect) => ({
		x: rect.x,
		y: viewport.top,
		w: rect.w,
		h: viewport.h - viewport.top
	}));
}

/** Top-right corner below the top bar: where OJ's icon starts. */
export function topRightCorner(size: OjSize, viewport: OjViewport): OjPoint {
	return clampIntoViewport(
		{ x: viewport.w - size.w - OJ_EDGE_MARGIN_PX, y: viewport.top + OJ_EDGE_MARGIN_PX },
		size,
		viewport
	);
}

/** The icon's default: the clear spot nearest the top-right corner. */
export function defaultIconPlace(obstacles: readonly OjRect[], viewport: OjViewport): OjPoint {
	const prefer = topRightCorner(OJ_ICON_SIZE, viewport);
	return nearestClearPlace(OJ_ICON_SIZE, obstacles, viewport, prefer) ?? prefer;
}

/**
 * The popover's default: full size and clear if it fits anywhere, nearest the icon; else
 * narrower, then shorter, down to OJ_POPOVER_MIN; else full size beside the icon, clamped.
 */
export function defaultPopoverRect(
	obstacles: readonly OjRect[],
	viewport: OjViewport,
	icon: OjPoint
): OjRect {
	const preferFor = (size: OjSize): OjPoint =>
		clampIntoViewport({ x: icon.x + OJ_ICON_SIZE.w - size.w, y: icon.y }, size, viewport);
	const sizes: OjSize[] = [];
	for (let w = OJ_POPOVER_SIZE.w; w >= OJ_POPOVER_MIN.w; w -= 4)
		sizes.push({ w, h: OJ_POPOVER_SIZE.h });
	for (let h = OJ_POPOVER_SIZE.h - 40; h >= OJ_POPOVER_MIN.h; h -= 40)
		sizes.push({ w: OJ_POPOVER_MIN.w, h });
	for (const size of sizes) {
		const fits = fitSize(size, viewport);
		const at = nearestClearPlace(fits, obstacles, viewport, preferFor(fits));
		if (at) return { ...at, ...fits };
	}
	const fits = fitSize(OJ_POPOVER_SIZE, viewport);
	return { ...preferFor(fits), ...fits };
}

/** A size no larger than the window allows. */
export function fitSize(size: OjSize, viewport: OjViewport): OjSize {
	const m = OJ_EDGE_MARGIN_PX;
	return {
		w: Math.max(1, Math.min(size.w, viewport.w - 2 * m)),
		h: Math.max(1, Math.min(size.h, viewport.h - viewport.top - 2 * m))
	};
}

/** Parse an agent's or storage's {x, y}; throws in plain words on anything else. */
export function parsePoint(value: unknown, what: string): OjPoint {
	const point = value as Partial<OjPoint> | null;
	if (
		typeof point !== 'object' ||
		point === null ||
		typeof point.x !== 'number' ||
		typeof point.y !== 'number' ||
		!Number.isFinite(point.x) ||
		!Number.isFinite(point.y)
	) {
		throw new TypeError(`${what} must be {x, y} with finite numbers`);
	}
	return { x: point.x, y: point.y };
}
