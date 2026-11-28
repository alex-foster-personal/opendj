/** UX-FLOAT-01: shared viewport clamp for trigger-relative floating surfaces. */

import { createFloatingViewportSettler } from '../rb/floating-surfaces';

export const VIEWPORT_MARGIN_PX = 8;
export const DEFAULT_FLOAT_GAP_PX = 4;

export type FloatingPlacement = 'below' | 'above' | 'right' | 'left';

export interface Size {
	width: number;
	height: number;
}

export interface ViewportSize {
	width: number;
	height: number;
}

export interface TriggerRect {
	left: number;
	top: number;
	width: number;
	height: number;
}

export interface FloatingBox {
	x: number;
	y: number;
}

const OPPOSITE: Record<FloatingPlacement, FloatingPlacement> = {
	below: 'above',
	above: 'below',
	right: 'left',
	left: 'right'
};

function _proposedPosition(
	trigger: TriggerRect,
	size: Size,
	placement: FloatingPlacement,
	gap: number
): FloatingBox {
	const triggerRight = trigger.left + trigger.width;
	const triggerBottom = trigger.top + trigger.height;
	switch (placement) {
		case 'below':
			return { x: trigger.left, y: triggerBottom + gap };
		case 'above':
			return { x: trigger.left, y: trigger.top - size.height - gap };
		case 'right':
			return { x: triggerRight + gap, y: trigger.top };
		case 'left':
			return { x: trigger.left - size.width - gap, y: trigger.top };
	}
}

/**
 * Whether a box at pos crosses the inset viewport along the axis that
 * `placement` moves it on. Only that axis can be fixed by flipping to the
 * opposite side; the cross axis is clampToViewport's job, so it must not veto
 * a flip. It used to: a trigger in the bottom-right corner whose tile
 * overflowed the right edge had its flip to `above` refused for that sideways
 * overflow, stayed `below`, and was clamped up over its own trigger, where the
 * tile swallowed the trigger's clicks (the app-shell comment-pin button in the
 * feedback dock, PR #4094).
 */
function _overflowsMainAxis(
	pos: FloatingBox,
	size: Size,
	viewport: ViewportSize,
	margin: number,
	placement: FloatingPlacement
): boolean {
	if (placement === 'below' || placement === 'above') {
		return pos.y < margin || pos.y + size.height > viewport.height - margin;
	}
	return pos.x < margin || pos.x + size.width > viewport.width - margin;
}

/** Shift a proposed top-left so the full box stays inside the viewport inset by margin. */
export function clampToViewport(
	x: number,
	y: number,
	size: Size,
	viewport: ViewportSize,
	margin: number = VIEWPORT_MARGIN_PX
): FloatingBox {
	const maxX = Math.max(margin, viewport.width - size.width - margin);
	const maxY = Math.max(margin, viewport.height - size.height - margin);
	return {
		x: Math.min(Math.max(x, margin), maxX),
		y: Math.min(Math.max(y, margin), maxY)
	};
}

/** Prefer `preferred` relative to `trigger`, flip when that side overflows, then clamp. */
export function placeFloating(input: {
	trigger: TriggerRect;
	size: Size;
	viewport: ViewportSize;
	preferred?: FloatingPlacement;
	gap?: number;
	margin?: number;
}): FloatingBox {
	const {
		trigger,
		size,
		viewport,
		preferred = 'below',
		gap = DEFAULT_FLOAT_GAP_PX,
		margin = VIEWPORT_MARGIN_PX
	} = input;

	let pos = _proposedPosition(trigger, size, preferred, gap);
	if (_overflowsMainAxis(pos, size, viewport, margin, preferred)) {
		const flipped = _proposedPosition(trigger, size, OPPOSITE[preferred], gap);
		if (!_overflowsMainAxis(flipped, size, viewport, margin, OPPOSITE[preferred])) {
			pos = flipped;
		}
	}
	return clampToViewport(pos.x, pos.y, size, viewport, margin);
}

/**
 * Pick a side of the real trigger, center the floating box on the trigger's
 * horizontal midpoint, then clamp. Surfaces wider than the trigger (the library
 * Key column hover card) must not pass a trigger as wide as the card: flip and
 * clamp then treat the card as its own anchor.
 */
export function placeFloatingCenteredOnTrigger(input: {
	trigger: TriggerRect;
	size: Size;
	viewport: ViewportSize;
	preferred?: FloatingPlacement;
	gap?: number;
	margin?: number;
}): FloatingBox {
	const {
		trigger,
		size,
		viewport,
		preferred = 'below',
		gap = DEFAULT_FLOAT_GAP_PX,
		margin = VIEWPORT_MARGIN_PX
	} = input;
	const placed = placeFloating({ trigger, size, viewport, preferred, gap, margin });
	const centeredX = trigger.left + trigger.width / 2 - size.width / 2;
	return clampToViewport(centeredX, placed.y, size, viewport, margin);
}

export interface TriggerFloatingOptions {
	getTrigger: () => HTMLElement | null;
	preferred?: FloatingPlacement;
	gap?: number;
}

/** Keep a fixed node clamped to its trigger after mount and on resize. */
export function triggerFloatingAction(
	node: HTMLElement,
	options: TriggerFloatingOptions
): { update: (next: TriggerFloatingOptions) => void; destroy: () => void } {
	let config = options;

	function place(): void {
		const trigger = config.getTrigger();
		if (trigger === null) return;
		// Out of flow BEFORE measuring: on a first open the node is still in
		// flow beside its trigger, which can stretch the trigger, and nothing
		// re-places it once the node leaves flow and the trigger shrinks back.
		node.style.position = 'fixed';
		const triggerRect = trigger.getBoundingClientRect();
		const width = node.offsetWidth;
		const height = node.offsetHeight;
		if (width <= 0 || height <= 0) return;
		const box = placeFloating({
			trigger: {
				left: triggerRect.left,
				top: triggerRect.top,
				width: triggerRect.width,
				height: triggerRect.height
			},
			size: { width, height },
			viewport: { width: window.innerWidth, height: window.innerHeight },
			preferred: config.preferred ?? 'below',
			gap: config.gap ?? DEFAULT_FLOAT_GAP_PX
		});
		node.style.left = `${Math.round(box.x)}px`;
		node.style.top = `${Math.round(box.y)}px`;
	}

	const ro = new ResizeObserver(() => place());
	ro.observe(node);
	const settle = createFloatingViewportSettler(
		() => ({ width: window.innerWidth, height: window.innerHeight }),
		() => place()
	);
	const onResize = (): void => {
		place();
		settle.schedule();
	};
	const onScroll = (): void => place();
	window.addEventListener('resize', onResize);
	window.addEventListener('scroll', onScroll, true);
	requestAnimationFrame(() => place());

	return {
		update(next: TriggerFloatingOptions): void {
			config = next;
			place();
		},
		destroy(): void {
			settle.destroy();
			ro.disconnect();
			window.removeEventListener('resize', onResize);
			window.removeEventListener('scroll', onScroll, true);
		}
	};
}

export interface PointFloatingOptions {
	/** Requested top-left, usually the pointer position that opened the surface. */
	x: number;
	y: number;
}

/**
 * Keep a fixed node's full box inside the viewport, anchored at a point, for
 * EVERY size the node takes - not only its first one.
 *
 * A menu that opens on a "Loading..." row and then fills with its real items
 * grows after its first placement. Clamping once against the loading size
 * left the grown menu hanging below the viewport bottom (Show in playlists
 * opened near the bottom of the track list put its third item at y=736 in a
 * 720px window, where nothing can click it; a fixed node cannot be scrolled
 * into view). Re-clamping from the ORIGINAL point on every resize also lets a
 * menu that shrinks back return to the requested point rather than stay
 * pushed up.
 */
export function pointFloatingAction(
	node: HTMLElement,
	options: PointFloatingOptions
): { update: (next: PointFloatingOptions) => void; destroy: () => void } {
	let config = options;

	function place(): void {
		const width = node.offsetWidth;
		const height = node.offsetHeight;
		if (width <= 0 || height <= 0) return;
		const box = clampToViewport(
			config.x,
			config.y,
			{ width, height },
			{ width: window.innerWidth, height: window.innerHeight }
		);
		node.style.left = `${Math.round(box.x)}px`;
		node.style.top = `${Math.round(box.y)}px`;
	}

	const ro = new ResizeObserver(() => place());
	ro.observe(node);
	const settle = createFloatingViewportSettler(
		() => ({ width: window.innerWidth, height: window.innerHeight }),
		() => place()
	);
	const onResize = (): void => {
		place();
		settle.schedule();
	};
	window.addEventListener('resize', onResize);
	place();

	return {
		update(next: PointFloatingOptions): void {
			config = next;
			place();
		},
		destroy(): void {
			settle.destroy();
			ro.disconnect();
			window.removeEventListener('resize', onResize);
		}
	};
}

export interface ViewportFloatingPopoverOptions {
	preferred?: FloatingPlacement;
	gap?: number;
}

/** Positions a popover with `position: fixed` relative to its parent trigger. */
export function viewportFloatingPopover(
	popover: HTMLElement,
	options: ViewportFloatingPopoverOptions = {}
): { destroy: () => void } {
	const triggerEl = popover.parentElement;
	if (triggerEl === null) return { destroy: () => {} };

	const preferred = options.preferred ?? 'above';
	const gap = options.gap ?? DEFAULT_FLOAT_GAP_PX;

	function place(): void {
		if (triggerEl === null) return;
		const triggerRect = triggerEl.getBoundingClientRect();
		const width = popover.offsetWidth;
		const height = popover.offsetHeight;
		if (width <= 0 || height <= 0) return;
		const box = placeFloating({
			trigger: {
				left: triggerRect.left,
				top: triggerRect.top,
				width: triggerRect.width,
				height: triggerRect.height
			},
			size: { width, height },
			viewport: { width: window.innerWidth, height: window.innerHeight },
			preferred,
			gap
		});
		popover.style.position = 'fixed';
		popover.style.left = `${Math.round(box.x)}px`;
		popover.style.top = `${Math.round(box.y)}px`;
		popover.style.right = 'auto';
		popover.style.bottom = 'auto';
	}

	const onShow = (): void => {
		requestAnimationFrame(place);
	};

	triggerEl.addEventListener('pointerenter', onShow);
	triggerEl.addEventListener('focusin', onShow);
	window.addEventListener('resize', place);

	return {
		destroy(): void {
			triggerEl.removeEventListener('pointerenter', onShow);
			triggerEl.removeEventListener('focusin', onShow);
			window.removeEventListener('resize', place);
		}
	};
}

// ------------------------------------------------- explainers inside modals (UX-FLOAT-15676)

/**
 * The modal box an explainer's trigger sits in, or null: the nearest
 * `[data-explainer-modal]` (the opt-in a modal without `aria-modal` uses, e.g.
 * the sampler edit modal), `[aria-modal="true"]` or open `<dialog>`.
 */
export const EXPLAINER_MODAL_SELECTOR = '[data-explainer-modal], [aria-modal="true"], dialog[open]';

export function explainerModalRect(trigger: Element): TriggerRect | null {
	const modal = trigger.closest(EXPLAINER_MODAL_SELECTOR);
	if (modal === null) return null;
	const r = modal.getBoundingClientRect();
	return { left: r.left, top: r.top, width: r.width, height: r.height };
}

/**
 * Owner, Mon 16 Nov 2026: "explainers for items in modals should appear
 * outside of those modals". Beside the modal box at the trigger's height
 * (right first, then left), else below it, else above it; never over the
 * modal's own content. Only when the modal leaves no room on any side (it
 * fills the window) does it fall back to placing beside the trigger.
 */
export function placeOutsideModal(input: {
	trigger: TriggerRect;
	modal: TriggerRect;
	size: Size;
	viewport: ViewportSize;
	gap?: number;
	margin?: number;
}): FloatingBox & { side: FloatingPlacement | 'fallback' } {
	const { trigger, modal, size, viewport, gap = 8, margin = VIEWPORT_MARGIN_PX } = input;
	const modalRight = modal.left + modal.width;
	const modalBottom = modal.top + modal.height;
	const clampY = (y: number): number =>
		Math.min(Math.max(y, margin), Math.max(margin, viewport.height - size.height - margin));
	const clampX = (x: number): number =>
		Math.min(Math.max(x, margin), Math.max(margin, viewport.width - size.width - margin));
	const rightX = modalRight + gap;
	if (rightX + size.width <= viewport.width - margin) {
		return { x: rightX, y: clampY(trigger.top), side: 'right' };
	}
	const leftX = modal.left - gap - size.width;
	if (leftX >= margin) return { x: leftX, y: clampY(trigger.top), side: 'left' };
	const belowY = modalBottom + gap;
	if (belowY + size.height <= viewport.height - margin) {
		return { x: clampX(trigger.left), y: belowY, side: 'below' };
	}
	const aboveY = modal.top - gap - size.height;
	if (aboveY >= margin) return { x: clampX(trigger.left), y: aboveY, side: 'above' };
	const box = placeFloating({ trigger, size, viewport, preferred: 'right', gap, margin });
	return { ...box, side: 'fallback' };
}
