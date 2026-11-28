/**
 * Issue #9432: Shift + right Option (KeyboardEvent.code 'AltRight'), outside
 * text entry, toggles the large library through the toggle_large_library
 * performance command. Left Option keeps its technically-working reveal.
 *
 * SETNOTE-17115 (the maintainer, Sat 28 Nov 2026: "toggle on-off with right opt.") gave a
 * lone right Option tap to the Set notes pad, so the large library moved to the
 * Shift chord. Shift must already be down when right Option goes down: that
 * order is what keeps the Set notes tap detector from arming on the same press.
 */
import { isTextEntryTarget } from '$lib/keyboard/text-entry-target';

export interface LargeLibraryHotkeyEvent {
	code: string;
	metaKey: boolean;
	ctrlKey: boolean;
	shiftKey: boolean;
	repeat?: boolean;
	target: EventTarget | null;
}

export function isLargeLibraryHotkey(e: LargeLibraryHotkeyEvent): boolean {
	if (e.code !== 'AltRight' || e.repeat) return false;
	if (e.metaKey || e.ctrlKey || !e.shiftKey) return false;
	return !isTextEntryTarget(e.target);
}

export function installLargeLibraryHotkey(dispatch: () => void): () => void {
	const onKey = (e: KeyboardEvent): void => {
		if (!isLargeLibraryHotkey(e)) return;
		e.preventDefault();
		dispatch();
	};
	window.addEventListener('keydown', onKey);
	return () => window.removeEventListener('keydown', onKey);
}
