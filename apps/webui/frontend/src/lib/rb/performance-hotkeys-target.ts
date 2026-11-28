const INTERACTIVE_TAGS = new Set([
	'AUDIO',
	'BUTTON',
	'DETAILS',
	'INPUT',
	'SELECT',
	'SUMMARY',
	'TEXTAREA',
	'VIDEO'
]);
const INTERACTIVE_ROLES = new Set([
	'application',
	'button',
	'checkbox',
	'combobox',
	'grid',
	'gridcell',
	'link',
	'listbox',
	'menu',
	'menubar',
	'menuitem',
	'menuitemcheckbox',
	'menuitemradio',
	'option',
	'radio',
	'radiogroup',
	'scrollbar',
	'searchbox',
	'slider',
	'spinbutton',
	'switch',
	'tab',
	'tablist',
	'textbox',
	'tree',
	'treegrid',
	'treeitem'
]);

/**
 * Explicit opt-out for a pointer-only control that carries an ARIA role (so
 * screen readers still describe it correctly) but wires no `onkeydown` of its
 * own - currently only WaveRow.svelte's waveform-seek canvas
 * (role="slider", tabindex="-1"). See pin 18627f290052: that canvas's
 * onPointerDown skips preventDefault whenever the deck is empty or a command
 * is pending, so a click in exactly those states lets the browser's default
 * focus-on-click behavior land on it despite tabindex="-1" - and once it
 * holds focus, every performance hotkey (including 'm') silently no-opped.
 *
 * This is scoped to a data attribute, deliberately NOT to "any negative
 * tabindex": a negative tabindex is a completely normal way to make an
 * element focusable-only-programmatically (roving-tabindex ARIA widgets,
 * modal focus traps, a contenteditable node, a native <input>/<button> a
 * script focuses) while it still owns real keyboard behavior. Keying the
 * exception off tabindex sign alone would have swallowed every one of those
 * keystrokes into the global performance hotkeys instead.
 */
export const POINTER_ONLY_HOTKEY_PASSTHROUGH_ATTR = 'data-hotkey-pointer-only';

/**
 * True when the browser owns the focused element's keyboard behavior.
 *
 * Performance shortcuts are global only while focus is on page chrome. Native
 * controls need Tab to move focus and Space to activate their own action,
 * except for explicit pointer-only controls handled below.
 */
export function isNativeInteractiveTarget(target: EventTarget | null): boolean {
	const ElementCtor = globalThis.Element;
	if (ElementCtor !== undefined) {
		if (!(target instanceof ElementCtor)) return false;
	} else if (target === null || typeof target !== 'object') {
		return false;
	}
	const el = target as Element;
	if (el.hasAttribute(POINTER_ONLY_HOTKEY_PASSTHROUGH_ATTR)) return false;
	if (el.hasAttribute('tabindex')) return true;
	if (INTERACTIVE_ROLES.has(el.getAttribute('role') ?? '')) return true;
	const HTMLElementCtor = globalThis.HTMLElement;
	if (HTMLElementCtor !== undefined) {
		if (!(el instanceof HTMLElementCtor)) return false;
		if (el.isContentEditable || INTERACTIVE_TAGS.has(el.tagName)) return true;
		if (el.tagName === 'A' && el.hasAttribute('href')) return true;
		return false;
	}
	const html = el as {
		tagName?: string;
		isContentEditable?: boolean;
		hasAttribute?: (name: string) => boolean;
	};
	if (html.isContentEditable === true) return true;
	if (html.tagName !== undefined && INTERACTIVE_TAGS.has(html.tagName)) return true;
	if (html.tagName === 'A' && html.hasAttribute?.('href') === true) return true;
	return false;
}

/**
 * True when a focused target must keep Space for its native activation.
 *
 * Track rows and range sliders have no native Space activation, so the global
 * transport shortcut may claim it on those two hosts. Descendants are not
 * inspected here: a button or editor inside a row keeps its own Space key.
 */
export function isNativeSpaceTarget(target: EventTarget | null): boolean {
	if (!isNativeInteractiveTarget(target)) return false;
	const el = target as Element & { type?: string };
	if (el.getAttribute('data-testid') === 'track-row') return false;
	return !(el.tagName === 'INPUT' && (el.type ?? '').toLowerCase() === 'range');
}

const MENU_ITEM_ROLES = new Set(['menuitem', 'menuitemcheckbox', 'menuitemradio']);
const MENU_KEYS = new Set(['ArrowUp', 'ArrowDown', 'Home', 'End', 'Enter', ' ', 'Escape', 'Tab']);

/** True when a menu key lands on a focused menu item, so the menu owns it, not a page hotkey (#14632). */
export function isMenuItemKeyTarget(target: EventTarget | null, key: string): boolean {
	if (!(target instanceof Element)) return false;
	return MENU_ITEM_ROLES.has(target.getAttribute('role') ?? '') && MENU_KEYS.has(key);
}
