/**
 * Drag OJ's icon or popover (OJ-MON16): pointer capture on the element only, so the page
 * underneath never sees the drag and nothing reflows. The caller draws the live place as a
 * transform; a press that never moves past OJ_DRAG_SLOP_PX is a click.
 */
import type { OjPoint } from './oj-place';

/** Movement under this is still a click (Apple HIG drag threshold is a few points). */
export const OJ_DRAG_SLOP_PX = 4;

export interface OjDragOptions {
	/** Where the dragged thing sits when the press starts. */
	origin: () => OjPoint;
	/** Live place while dragging (already offset by the pointer movement). */
	onmove: (at: OjPoint) => void;
	/** Released after a drag: the caller snaps, clamps and keeps the place. */
	ondrop: (at: OjPoint) => void;
	/** Released without a drag. */
	onclick?: () => void;
	/** Whether a press on this target may start a drag; absent means anywhere on the element. */
	accepts?: (target: Element | null) => boolean;
}

/** Where a drag that started at `origin` with the pointer at `start` puts the element now. */
export function dragPlace(origin: OjPoint, start: OjPoint, now: OjPoint): OjPoint {
	return { x: origin.x + now.x - start.x, y: origin.y + now.y - start.y };
}

export function movedPastSlop(start: OjPoint, now: OjPoint): boolean {
	return Math.hypot(now.x - start.x, now.y - start.y) > OJ_DRAG_SLOP_PX;
}

/** Svelte action: `use:ojDrag={options}`. */
export function ojDrag(node: HTMLElement, initial: OjDragOptions) {
	let options = initial;
	let start: OjPoint | null = null;
	let origin: OjPoint = { x: 0, y: 0 };
	let dragging = false;
	let pointerId = -1;

	function down(event: PointerEvent): void {
		if (event.button !== 0) return;
		const target = event.target instanceof Element ? event.target : null;
		if (options.accepts && !options.accepts(target)) return;
		start = { x: event.clientX, y: event.clientY };
		origin = options.origin();
		dragging = false;
		pointerId = event.pointerId;
		node.setPointerCapture(pointerId);
	}

	function move(event: PointerEvent): void {
		if (start === null || event.pointerId !== pointerId) return;
		const now = { x: event.clientX, y: event.clientY };
		if (!dragging && !movedPastSlop(start, now)) return;
		dragging = true;
		options.onmove(dragPlace(origin, start, now));
	}

	function up(event: PointerEvent): void {
		if (start === null || event.pointerId !== pointerId) return;
		const now = { x: event.clientX, y: event.clientY };
		const wasDrag = dragging;
		const at = dragPlace(origin, start, now);
		start = null;
		dragging = false;
		if (node.hasPointerCapture(event.pointerId)) node.releasePointerCapture(event.pointerId);
		if (wasDrag) options.ondrop(at);
		else if (event.type === 'pointerup') options.onclick?.();
	}

	node.addEventListener('pointerdown', down);
	node.addEventListener('pointermove', move);
	node.addEventListener('pointerup', up);
	node.addEventListener('pointercancel', up);
	return {
		update(next: OjDragOptions) {
			options = next;
		},
		destroy() {
			node.removeEventListener('pointerdown', down);
			node.removeEventListener('pointermove', move);
			node.removeEventListener('pointerup', up);
			node.removeEventListener('pointercancel', up);
		}
	};
}

/** The popover drags by its header only, never from a control in it. */
export function ojHeaderGrab(target: Element | null): boolean {
	return (
		target?.closest('.agent-sidebar > header') != null &&
		target.closest('button, a, input, select, textarea, [role="menu"]') == null
	);
}
