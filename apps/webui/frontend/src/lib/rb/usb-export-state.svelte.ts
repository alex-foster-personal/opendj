import { refreshUsbVolumes } from '$lib/rb/usb-tracker.svelte';
import { registerQuitVeto } from '$lib/shell/quit-gate-state';

import { AFTER_WRITE_PROBLEMS } from './usb-export-apply-outcomes';
import { exportTargets, nextEjectWatch } from './usb-export-targets';
import type {
	CheckedUsbPlan,
	EjectWatch,
	UsbBusy,
	UsbExportReadback,
	UsbExportStep,
	UsbProblem
} from './usb-export-types';
import type { UsbDiscoveryState, UsbVolumeKnown } from '$lib/rb/usb-tracker.svelte';

export const usbExport = $state({
	open: false,
	step: 'edit' as UsbExportStep,
	/** mount_path of the chosen stick; null until the user picks one. */
	targetPath: null as string | null,
	/** Listing id (`vol:<VolumeUUID>`) of the chosen stick, set with targetPath:
	 * a path alone cannot tell two sticks with the same label apart. */
	targetId: null as string | null,
	templatePath: '',
	playlistName: '',
	trackIdsText: '',
	plan: null as CheckedUsbPlan | null,
	readback: null as UsbExportReadback | null,
	problem: null as UsbProblem | null,
	/** mount_path currently being ejected, so only that row shows busy. */
	ejecting: null as string | null,
	ejectNotice: null as string | null,
	/** Which stick `ejectNotice` is about; see EjectWatch. */
	ejectWatch: null as EjectWatch | null,
	ejectProblem: null as UsbProblem | null,
	/** Non-null while a device operation runs; see UsbBusy. */
	busy: null as UsbBusy | null,
	/** Why the last close or entry was refused while busy; cleared when it settles. */
	busyNotice: null as string | null
});

let _lastToken = 0;

/** Claim the single operation slot, or refuse (null) and say why. */
export function _begin(kind: UsbBusy['kind'], label: string): number | null {
	if (usbExport.busy !== null) {
		_refuseWhileBusy();
		return null;
	}
	_lastToken += 1;
	usbExport.busy = { token: _lastToken, kind, label };
	usbExport.busyNotice = null;
	return _lastToken;
}

/** True while `token` still owns the slot; a settled or foreign answer writes nothing. */
export function _owns(token: number): boolean {
	return usbExport.busy?.token === token;
}

export function _end(token: number): void {
	if (!_owns(token)) return;
	usbExport.busy = null;
	usbExport.busyNotice = null;
}

export function _refuseWhileBusy(): void {
	const busy = usbExport.busy;
	if (busy === null) return;
	usbExport.open = true;
	usbExport.busyNotice = `${busy.label} - wait for it to finish before closing or starting anything else.`;
}

/** True while a plan, write or eject is in flight (the close paths are inert). */
export function usbExportBusy(): boolean {
	return usbExport.busy !== null;
}

/**
 * Refuse an in-app navigation that would unmount the screen while a device
 * operation runs (true = refused; the screen stays up and says why). A
 * client-side navigation that stays on the same route keeps the screen
 * mounted, so it is not refused; a document unload (a reload of that same
 * route, a window close, an external link) tears the screen down whatever the
 * route ids say, so it always is (Sol P1 4397722418). Nothing is refused once
 * the operation has settled.
 */
export function refuseNavigationWhileUsbBusy(
	fromRouteId: string | null,
	toRouteId: string | null,
	willUnload = false
): boolean {
	if (usbExport.busy === null) return false;
	if (!willUnload && fromRouteId !== null && fromRouteId === toRouteId) return false;
	_refuseWhileBusy();
	return true;
}

// The desktop shell's quit (window close, Cmd-Q) is not a page navigation, so
// it is refused here, the same way, while a plan, write or eject runs.
registerQuitVeto(() => refuseNavigationWhileUsbBusy(null, null));

/** The screen is a modal <dialog>: it sits in the browser's top layer and makes
 * the rest of the page inert, so the shell's quit confirm (an ordinary overlay)
 * would open unseen and unclickable beneath it while Enter still confirmed it.
 * An idle screen closes when the confirm opens (Codex P2 4293176283); the pick
 * and plan stay in this store. While an operation runs the quit is vetoed, so
 * the confirm never opens. */
export function closeForQuitConfirm(quitConfirmOpen: boolean): void {
	if (quitConfirmOpen && usbExport.open && usbExport.busy === null) usbExport.open = false;
}

// How many USB export screens are mounted right now. The screen counts itself
// in and out, so an action that needs the screen up (Eject from a stick's
// menu) can check it is there after the lazy chunk loads (Codex P1 4291127157).
let _screenMounts = 0;

/** Call when a USB export screen mounts; the returned function, on unmount. */
export function countUsbExportScreenMount(): () => void {
	_screenMounts += 1;
	let counted = true;
	return () => {
		if (!counted) return;
		counted = false;
		_screenMounts -= 1;
	};
}

export function usbExportScreenMounted(): boolean {
	return _screenMounts > 0;
}

/** A fresh open drops the last eject's outcome: it names no stick identity,
 * so after a close it would sit beside whatever stick is mounted now, a
 * same-label replacement included, and say "you can pull it out" about a
 * mounted device (Codex P2 4301471569). An open over a screen already up
 * keeps it. */
export function openUsbExport(): void {
	if (!usbExport.open) {
		usbExport.ejectNotice = null;
		usbExport.ejectWatch = null;
		usbExport.ejectProblem = null;
	}
	usbExport.open = true;
	void refreshUsbVolumes();
}

/** A playlist's "Export to USB..." (USBEXP-04): open the screen with its name.
 * Track ids stay empty: they come from the template, not from the library. */
export function openUsbExportForPlaylist(name: string): boolean {
	if (usbExport.busy !== null) {
		// Never re-target the screen under a running operation.
		_refuseWhileBusy();
		return false;
	}
	// Every playlist-menu invocation is a new export intent, even for a playlist
	// with the same name as the last one: a plan checked for that one must not
	// carry over (two playlists can share a name).
	usbExport.playlistName = name;
	usbExport.trackIdsText = '';
	resetUsbExportPlan();
	openUsbExport();
	return true;
}

/** Close the screen, unless a device operation is running: then it stays
 * visible with its progress, and the refusal says why (false). */
export function closeUsbExport(): boolean {
	if (usbExport.busy !== null) {
		_refuseWhileBusy();
		return false;
	}
	usbExport.open = false;
	return true;
}

/** Follow the eject notice through a listing the screen just received. */
export function followEjectNotice(
	volumes: readonly UsbVolumeKnown[],
	tracker: { scannedAt: number | null; discovery: UsbDiscoveryState; listingSeq: number }
): void {
	const watch = usbExport.ejectWatch;
	if (watch === null) return;
	const next = nextEjectWatch(watch, volumes, tracker);
	if (next === watch) return;
	usbExport.ejectWatch = next;
	if (next === null) usbExport.ejectNotice = null;
}

/** Any edit to the inputs voids a reviewed plan: apply must run the exact
 * plan the user looked at, so a stale one is dropped rather than reused. */
export function resetUsbExportPlan(): void {
	// A running plan or write owns these fields until it settles.
	if (usbExport.busy !== null) return;
	_resetPlan();
}

/** The picked stick left a healthy scan: drop the pick and its plan, but keep
 * what a finished write said about the stick (a warning or a verified readback);
 * that matters most exactly when the stick was pulled out during the write. */
export function forgetVanishedTarget(): void {
	if (usbExport.busy !== null) return;
	_clearTargetKeepingResult();
}

/** Drops the picked stick and its unwritten plan, keeping what a finished write
 * left: an after-write warning and a verified readback outlive the stick, both
 * when it leaves the scan and when it is ejected (Codex P2 4300993872). */
export function _clearTargetKeepingResult(): void {
	usbExport.targetPath = null;
	usbExport.targetId = null;
	if (usbExport.problem !== null && !AFTER_WRITE_PROBLEMS.has(usbExport.problem.code))
		usbExport.problem = null;
	// A verified write keeps its spent plan: the done line names the stick it
	// wrote from it, and Write is not offered once done (Codex P2 4293421286).
	if (usbExport.step === 'done') return;
	usbExport.plan = null;
	usbExport.step = 'edit';
}

function _resetPlan(): void {
	usbExport.plan = null;
	usbExport.readback = null;
	usbExport.problem = null;
	usbExport.step = 'edit';
}
