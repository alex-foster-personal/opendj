import { accountOverlay } from '$lib/account/overlay.svelte';
import { signInOverlay } from '$lib/auth/sign-in-overlay.svelte';
import { isStageOverlayOpen } from '$lib/components/lyrics/stage-overlay-loader';
import { isHotkeysOverlayOpen } from '$lib/components/rb/hotkeys/hotkeys-overlay.svelte';
import { isSettingsOpen } from '$lib/settings/overlay.svelte';
import { isSetupOverlayOpen } from '$lib/setup/overlay.svelte';
import { isQuitConfirmOpen } from '$lib/shell/quit-gate-state';

/** Every overlay the root layout mounts that `anyRootOverlayOpen` checks. A
 * unit test reads `src/routes/+layout.svelte` and fails on any `*Overlay` it
 * mounts that is missing here, so a new root overlay cannot be missed. */
export const ROOT_OVERLAY_NAMES = [
	'SettingsOverlay',
	'SetupOverlay',
	'HotkeysOverlay',
	'AccountOverlay',
	'SignInOverlay',
	'StageOverlay',
	'QuitConfirmOverlay'
] as const;

/** True when any root-layout modal overlay is open (settings, setup, account, etc.). */
export function anyRootOverlayOpen(): boolean {
	return (
		isSettingsOpen() ||
		isSetupOverlayOpen() ||
		isHotkeysOverlayOpen() ||
		accountOverlay.open ||
		signInOverlay.open ||
		isStageOverlayOpen() ||
		isQuitConfirmOpen()
	);
}
