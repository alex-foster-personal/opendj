/** Place a reply-button description beside the OJ panel, never over it (OJ-16974). */

export const DESCRIPTION_GAP_PX = 8;

export interface Box {
	left: number;
	right: number;
	top: number;
	bottom: number;
}

export interface Size {
	width: number;
	height: number;
}

/** Top-left of the card, in viewport coordinates, to the left of the panel when it fits. */
export function descriptionBesidePanel(
	panel: Box,
	button: Box,
	card: Size,
	viewport: Size,
	gap = DESCRIPTION_GAP_PX
): { left: number; top: number } {
	const preferLeft = panel.left - gap - card.width;
	const left =
		preferLeft >= 0
			? preferLeft
			: Math.min(panel.right + gap, Math.max(0, viewport.width - card.width));
	const rawTop = button.top;
	const maxTop = Math.max(0, viewport.height - card.height);
	const top = Math.min(Math.max(0, rawTop), maxTop);
	return { left, top };
}

export function choiceLine(label: string, description?: string | null): string {
	const trimmed = description?.trim() ?? '';
	return trimmed ? `${label} — ${trimmed}` : label;
}

/** Move a tooltip node onto document.body so a transformed panel cannot cover or clip it. */
export function portalToBody(node: HTMLElement): { destroy: () => void } {
	document.body.appendChild(node);
	return {
		destroy() {
			node.remove();
		}
	};
}
