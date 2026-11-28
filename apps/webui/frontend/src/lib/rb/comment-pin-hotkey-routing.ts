import { isTextEntryTarget } from '$lib/keyboard/text-entry-target';
import { POINTER_ONLY_HOTKEY_PASSTHROUGH_ATTR } from '$lib/rb/performance-hotkeys-target';

export type CommentPinHotkeyAction = 'arm' | null;

export interface CommentPinKeyboardEventLike {
	key: string;
	target: EventTarget | null;
	metaKey: boolean;
	ctrlKey: boolean;
	altKey: boolean;
	shiftKey: boolean;
}

function _pointerOnlyPassthrough(target: EventTarget | null): boolean {
	return (
		typeof Element !== 'undefined' &&
		target instanceof Element &&
		target.hasAttribute(POINTER_ONLY_HOTKEY_PASSTHROUGH_ATTR)
	);
}

/** Marks a widget that owns plain letter keys while it has focus (the
 * compatible dropdown's T / M modes, PR #6574). Plain `m` inside it never
 * arms a pin; the Cmd+Shift+M backup still does. */
export const OWNS_LETTER_KEYS_ATTR = 'data-owns-letter-keys';

function _insideLetterKeyOwner(target: EventTarget | null): boolean {
	const closest = (target as { closest?: (selector: string) => unknown } | null)?.closest;
	return (
		typeof closest === 'function' && closest.call(target, `[${OWNS_LETTER_KEYS_ATTR}]`) != null
	);
}

/**
 * Pure routing for arming comment-pin placement via keyboard.
 *
 * There is deliberately no Settings veto (pin 28a5effd): pins are placed on
 * the Settings overlay like on any other surface, and the placement layer
 * stacks above it. Plain `m` stands down for text entry and native controls
 * that own type-ahead, including a focused `<select>`, as well as inside a
 * widget marked with OWNS_LETTER_KEYS_ATTR.
 */
export function resolveCommentPinHotkey(e: CommentPinKeyboardEventLike): CommentPinHotkeyAction {
	if (e.key !== 'm' && e.key !== 'M') return null;
	const backup = (e.metaKey || e.ctrlKey) && e.shiftKey && !e.altKey;
	if (backup) return 'arm';
	if (e.metaKey || e.ctrlKey || e.altKey) return null;
	if (_insideLetterKeyOwner(e.target)) return null;
	if (isTextEntryTarget(e.target)) {
		return _pointerOnlyPassthrough(e.target) ? 'arm' : null;
	}
	return 'arm';
}
