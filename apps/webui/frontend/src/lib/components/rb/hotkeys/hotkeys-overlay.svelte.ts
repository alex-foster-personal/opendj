/**
 * Global hotkeys overlay open/close + view/query.
 * Mounted from root layout so "/" and "?" work on /performance and the shell.
 *
 * #12271: every close path (Esc, the X button, "?" again, "/" release) sets
 * open false, which unmounts the dialog; its focusTrap hands focus back.
 */
import {
	createHotkeysOverlayMachine,
	isHotkeysOverlayVisible,
	type HotkeysOverlayGestureState
} from './hotkeys-gesture';
import type { HotkeysOverlayView } from './hotkeys-filter';
import {
	hotkeysOverlayKeymapSections,
	type HotkeysOverlayKeymapSection
} from './hotkeys-overlay-sections';
import { effectiveKeymap, getKeymapPreset, type KeymapOverrides } from '$lib/keyboard/keymap';

const machine = createHotkeysOverlayMachine();

let open = $state(false);
let view = $state<HotkeysOverlayView>('grid');
let query = $state('');

function _pull(): void {
	const next: HotkeysOverlayGestureState = machine.getState();
	open = isHotkeysOverlayVisible(next);
	view = next.view;
	query = next.query;
}

export function isHotkeysOverlayOpen(): boolean {
	return open;
}

export function getHotkeysOverlayQuery(): string {
	return query;
}

export function getHotkeysOverlayView(): HotkeysOverlayView {
	return view;
}

export function beginHotkeysOverlayHold(): void {
	machine.slashKeyDown();
	_pull();
}

export function endHotkeysOverlayHold(): void {
	machine.slashKeyUp();
	_pull();
}

export function resolveHotkeysOverlayHoldOnBlur(): void {
	machine.resolveBlur();
	_pull();
}

export function showHotkeysOverlay(): void {
	machine.show();
	_pull();
}

export function hideHotkeysOverlay(): void {
	machine.hide();
	_pull();
}

export function toggleHotkeysOverlay(): void {
	machine.toggle();
	_pull();
}

export function setHotkeysOverlayView(next: HotkeysOverlayView): void {
	machine.setView(next);
	_pull();
}

export function setHotkeysOverlayQuery(next: string): void {
	machine.setQuery(next);
	_pull();
}

/** #10348: the effective keymap (active preset plus the user's overrides) as overlay
 * rows in the seven sections. The caller passes `uiPrefs.keyboard`, the pref the keymap
 * runtime resolves chords against: importing keymap-runtime here would close an import
 * cycle through performance-ipc, and importing prefs would run its page listeners in
 * every module that loads the overlay. */
export function hotkeysOverlayKeymapRows(keyboard: {
	preset: string;
	overrides: KeymapOverrides;
}): HotkeysOverlayKeymapSection[] {
	return hotkeysOverlayKeymapSections(
		effectiveKeymap(getKeymapPreset(keyboard.preset), keyboard.overrides)
	);
}

/** Reactive snapshot for Svelte components (read via $derived in overlay). */
export const hotkeysOverlay = {
	get open() {
		return open;
	},
	get view() {
		return view;
	},
	get query() {
		return query;
	}
};
