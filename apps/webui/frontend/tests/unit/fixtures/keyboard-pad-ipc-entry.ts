/** Shared-graph entry for keyboard-pad-mode.test.mjs: the dispatcher, pad mode state and the Keyboard pad helpers in one bundle. */
export * from '$lib/rb/performance-ipc.svelte';
export { keyboardCueFor } from '$lib/rb/pad-mode-state.svelte';
export {
	KEYBOARD_PADS,
	keyboardCueCommand,
	keyboardPadBlockedReason,
	keyboardPadCommands,
	keyboardPadLabel,
	playKeyboardPad
} from '$lib/rb/keyboard-pads';
export { PAD_MODE_CATALOG, padModeMenuLabel } from '$lib/rb/pad-mode-catalog';
