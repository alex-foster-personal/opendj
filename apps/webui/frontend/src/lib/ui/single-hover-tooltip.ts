/**
 * One hover tooltip for the desktop shell.
 *
 * Controls carry help on the HTML `title` attribute (the house rule for
 * numeric readouts, and the text WebKit shows as a native macOS tooltip).
 * This layer draws that same string in our own tooltip. While it is showing,
 * the live `title` is parked on `data-tip` so WKWebView does not draw a
 * second, native tooltip on top. Every titled ANCESTOR is parked too: with
 * only the nearest title gone, the browser falls back to the next one up and
 * still draws a native tooltip (the deck stems chips inside the titled stems
 * row, Tue 6 Oct 2026). Pointer leave puts every `title` back.
 *
 * `apps/webui/frontend/src/lib/audio-engine/rust-inert.ts` watches `title`
 * and writes its own string back. It treats `data-tip-parked` as a temporary
 * park and does not record the missing attribute as the control's title.
 *
 * A component can rewrite `title` while it is parked (the skin button names
 * the new skin the moment it is clicked). That newer string wins: it moves
 * onto `data-tip`, the open tip shows it, and leave restores it. Writing the
 * old parked string back would leave the title stale for good, because Svelte
 * never rewrites an attribute whose value it believes is unchanged (Wed 7 Oct
 * 2026: the Default skin's button kept saying "Skin: Gothic").
 */
import { explainerModalRect, placeFloating, placeOutsideModal } from '$lib/ui/clamp-to-viewport';
import { OVERLAY_Z_INDEX } from '$lib/overlays/overlay-stack';
import { TOOLTIP_PACKED } from '$lib/ui/tooltip-timing';

/** Set on an element whose live `title` is parked for the custom tooltip. */
export const TIP_PARKED_ATTR = 'data-tip-parked';

/** The parked help string. Screen readers also get it via `aria-describedby`. */
export const TIP_DATA_ATTR = 'data-tip';

/**
 * Set on a control that already draws its own rich hover card (ControlExplainer,
 * the top bar AutoPlay menu, the library hover popovers). Inside it this layer
 * draws no box, so the card is the one explainer. Titles are still parked, so
 * the native tooltip cannot show either.
 */
export const CUSTOM_TIP_ATTR = 'data-custom-tip';

/**
 * Set on the body of a hover card. A titled sub-control INSIDE the body (for
 * example a planned row in the AutoPlay menu) is its own control and gets its
 * own tip; anything outside the body, inside the host, stays suppressed.
 */
export const HOVER_CARD_ATTR = 'data-hover-card';

/** Whether the box may show for `host`, hovered at `target`. Nearest scope wins. */
export function hoverBoxAllowed(target: HTMLElement, host: HTMLElement): boolean {
	const scope = target.closest(`[${CUSTOM_TIP_ATTR}], [${HOVER_CARD_ATTR}]`);
	if (scope === null) return true;
	return scope.hasAttribute(HOVER_CARD_ATTR) && scope.contains(host);
}

const TIP_ID = 'single-hover-tip';
const DESCRIBED_BACKUP_ATTR = 'data-tip-describedby';

let installed = false;
let tipEl: HTMLDivElement | null = null;
let active: HTMLElement | null = null;
let showTimer: ReturnType<typeof setTimeout> | undefined;
/** Titled ancestors of `active` that this layer parked, restored on clear. */
let parkedAncestors: HTMLElement[] = [];
/** One `title` watcher per element this layer parked (see the header note). */
const titleWatchers = new Map<HTMLElement, MutationObserver>();

function _element(node: EventTarget | null): HTMLElement | null {
	if (node instanceof HTMLElement) return node;
	if (node instanceof Element) return node.parentElement;
	return null;
}

function _titledHost(target: HTMLElement): HTMLElement | null {
	const found = target.closest(`[title], [${TIP_PARKED_ATTR}]`);
	if (!(found instanceof HTMLElement)) return null;
	if (found === tipEl) return null;
	return found;
}

function _text(el: HTMLElement): string | null {
	const live = el.getAttribute('title');
	if (live !== null && live.length > 0) return live;
	const parked = el.getAttribute(TIP_DATA_ATTR);
	if (parked !== null && parked.length > 0) return parked;
	return null;
}

function _ensureTip(): HTMLDivElement {
	if (tipEl !== null) return tipEl;
	const el = document.createElement('div');
	el.id = TIP_ID;
	el.className = 'single-hover-tip';
	el.setAttribute('role', 'tooltip');
	el.hidden = true;
	el.style.zIndex = String(OVERLAY_Z_INDEX.tooltip);
	document.body.appendChild(el);
	tipEl = el;
	return el;
}

function _place(host: HTMLElement, tip: HTMLDivElement): void {
	const rect = host.getBoundingClientRect();
	const width = tip.offsetWidth || 160;
	const height = tip.offsetHeight || 24;
	const trigger = { left: rect.left, top: rect.top, width: rect.width, height: rect.height };
	const size = { width, height };
	const viewport = { width: window.innerWidth || 800, height: window.innerHeight || 600 };
	// UX-FLOAT-15676: hover text for a control inside a modal sits beside the modal, not over it.
	const modal = explainerModalRect(host);
	const box =
		modal === null
			? placeFloating({ trigger, size, viewport, preferred: 'below', gap: 4 })
			: placeOutsideModal({ trigger, modal, size, viewport });
	tip.style.left = `${Math.round(box.x)}px`;
	tip.style.top = `${Math.round(box.y)}px`;
}

function _linkDescription(el: HTMLElement): void {
	if (el.getAttribute('aria-describedby')?.split(/\s+/).includes(TIP_ID)) return;
	if (!el.hasAttribute(DESCRIBED_BACKUP_ATTR)) {
		el.setAttribute(DESCRIBED_BACKUP_ATTR, el.getAttribute('aria-describedby') ?? '');
	}
	const prev = el.getAttribute(DESCRIBED_BACKUP_ATTR) ?? '';
	el.setAttribute('aria-describedby', prev.length > 0 ? `${prev} ${TIP_ID}` : TIP_ID);
}

function _unlinkDescription(el: HTMLElement): void {
	if (!el.hasAttribute(DESCRIBED_BACKUP_ATTR)) return;
	const prev = el.getAttribute(DESCRIBED_BACKUP_ATTR) ?? '';
	el.removeAttribute(DESCRIBED_BACKUP_ATTR);
	if (prev.length === 0) el.removeAttribute('aria-describedby');
	else el.setAttribute('aria-describedby', prev);
}

/** Park a live `title` so the native tooltip cannot show. Returns the text. */
export function parkHoverTitle(el: HTMLElement): string | null {
	const text = _text(el);
	if (text === null) return null;
	if (!el.hasAttribute(TIP_PARKED_ATTR)) {
		// The park flag goes on before `title` comes off. rust-inert's
		// MutationObserver then sees a parked control and does not treat the
		// cleared title as the component's new value, and does not write it back.
		el.setAttribute(TIP_DATA_ATTR, text);
		el.setAttribute(TIP_PARKED_ATTR, '');
		if (el.hasAttribute('title')) el.removeAttribute('title');
		_watchTitle(el);
	}
	_linkDescription(el);
	return text;
}

/**
 * Re-park a `title` the component wrote while `el` was parked. The new string
 * replaces the parked one, so the open tip and the restore both use it.
 */
function _adoptNewTitle(el: HTMLElement): void {
	if (!el.hasAttribute(TIP_PARKED_ATTR)) return;
	const live = el.getAttribute('title');
	if (live === null) return;
	el.removeAttribute('title');
	if (live.length === 0) return;
	el.setAttribute(TIP_DATA_ATTR, live);
	if (el === active && tipEl !== null && !tipEl.hidden) {
		tipEl.textContent = live;
		if (!tipEl.classList.contains('single-hover-tip-sr')) _place(el, tipEl);
	}
}

function _watchTitle(el: HTMLElement): void {
	if (typeof MutationObserver === 'undefined' || titleWatchers.has(el)) return;
	const watcher = new MutationObserver(() => _adoptNewTitle(el));
	watcher.observe(el, { attributes: true, attributeFilter: ['title'] });
	titleWatchers.set(el, watcher);
}

function _unwatchTitle(el: HTMLElement): void {
	titleWatchers.get(el)?.disconnect();
	titleWatchers.delete(el);
}

/** Put the parked help back on `title` and drop the custom description. */
export function restoreHoverTitle(el: HTMLElement): void {
	if (!el.hasAttribute(TIP_PARKED_ATTR) && !el.hasAttribute(TIP_DATA_ATTR)) {
		_unlinkDescription(el);
		return;
	}
	_unwatchTitle(el);
	// A live title here was written after the park and is newer than the
	// parked one; keep it rather than putting the old string back over it.
	const live = el.getAttribute('title');
	const text = live !== null && live.length > 0 ? live : el.getAttribute(TIP_DATA_ATTR);
	el.removeAttribute(TIP_PARKED_ATTR);
	el.removeAttribute(TIP_DATA_ATTR);
	_unlinkDescription(el);
	if (text !== null && text !== live) el.setAttribute('title', text);
}

function _hide(): void {
	if (tipEl === null) return;
	tipEl.hidden = true;
	tipEl.textContent = '';
}

function _show(host: HTMLElement, text: string, visible: boolean): void {
	const tip = _ensureTip();
	tip.hidden = false;
	tip.textContent = text;
	tip.classList.toggle('single-hover-tip-sr', !visible);
	if (visible) _place(host, tip);
}

/**
 * Park the live `title` of every ancestor of `host`, so no title is left in
 * the hovered chain for the native tooltip to fall back to. Ancestors are not
 * described by the tip (their help is not what is shown), and one already
 * parked by someone else is left to its owner.
 */
function _parkAncestors(host: HTMLElement): void {
	for (let n = host.parentElement; n !== null; n = n.parentElement) {
		if (n.hasAttribute(TIP_PARKED_ATTR)) continue;
		const live = n.getAttribute('title');
		if (live === null || live.length === 0) continue;
		n.setAttribute(TIP_DATA_ATTR, live);
		n.setAttribute(TIP_PARKED_ATTR, '');
		n.removeAttribute('title');
		_watchTitle(n);
		parkedAncestors.push(n);
	}
}

function _cancelShowTimer(): void {
	if (showTimer !== undefined) clearTimeout(showTimer);
	showTimer = undefined;
}

function _activate(host: HTMLElement, showBox: boolean): void {
	const text = parkHoverTitle(host);
	if (text === null) return;
	active = host;
	_parkAncestors(host);
	// Inside a rich explainer the popover is the visible tooltip. The same
	// string still sits in this node, clipped, so aria-describedby has a target.
	_show(host, text, showBox);
}

function _clear(): void {
	_cancelShowTimer();
	const prev = active;
	const ancestors = parkedAncestors;
	active = null;
	parkedAncestors = [];
	_hide();
	if (prev !== null) restoreHoverTitle(prev);
	for (const el of ancestors) restoreHoverTitle(el);
}

function _onOver(event: Event): void {
	const target = _element(event.target);
	if (target === null || target === tipEl) return;
	const host = _titledHost(target);
	if (host === null) {
		if (active !== null) _clear();
		return;
	}
	const showBox = hoverBoxAllowed(target, host);
	if (host === active) {
		if (!showBox) _hide();
		return;
	}
	_clear();
	_cancelShowTimer();
	const run = (): void => {
		showTimer = undefined;
		_activate(host, showBox);
	};
	if (TOOLTIP_PACKED.delay > 0) {
		showTimer = setTimeout(run, TOOLTIP_PACKED.delay);
	} else {
		run();
	}
}

function _onFocusIn(event: Event): void {
	_onOver(event);
}

function _onFocusOut(event: FocusEvent): void {
	if (active === null) return;
	const next = _element(event.relatedTarget);
	if (next !== null && (next === active || active.contains(next))) return;
	_clear();
}

function _onOut(event: PointerEvent): void {
	if (active === null && showTimer === undefined) return;
	const next = _element(event.relatedTarget);
	if (active !== null && next !== null && (next === active || active.contains(next))) return;
	_clear();
}

/**
 * Install the document hover tooltip once. Returns a remover for tests and
 * for layout unmount.
 */
export function installSingleHoverTooltip(doc: Document = document): () => void {
	if (installed) return () => {};
	installed = true;
	doc.addEventListener('pointerover', _onOver, true);
	doc.addEventListener('pointerout', _onOut, true);
	doc.addEventListener('focusin', _onFocusIn, true);
	doc.addEventListener('focusout', _onFocusOut, true);
	return () => {
		doc.removeEventListener('pointerover', _onOver, true);
		doc.removeEventListener('pointerout', _onOut, true);
		doc.removeEventListener('focusin', _onFocusIn, true);
		doc.removeEventListener('focusout', _onFocusOut, true);
		_clear();
		tipEl?.remove();
		tipEl = null;
		installed = false;
	};
}
