import { isQuitConfirmOpen, subscribeQuitConfirmOpen } from '$lib/shell/quit-gate-state';

import { closeForQuitConfirm } from './usb-export-state.svelte';

/**
 * USB export screen state (USBEXP-01, USBEXP-02, USBEXP-03).
 *
 * Drives the three server routes that already existed with no screen
 * (`/api/v1/usb-export/plan`, `/apply`, `/readback`) plus `/api/v1/usb/eject`.
 * The export they implement is narrow, and this module never claims more:
 * it writes ONE file, `PIONEER/rekordbox/exportLibrary.db`, onto an EMPTY
 * stick that carries the disposable marker, built from a rekordbox-made
 * template database. No audio files or waveforms are copied, so the result
 * is not a gig stick yet.
 *
 * Every refusal is shown with the daemon's own code and sentence. A write is
 * reported as done only after `/readback` answers `verified: true`.
 */

export type {
	CheckedUsbPlan,
	EjectWatch,
	UsbBusy,
	UsbExportPlan,
	UsbExportReadback,
	UsbExportStep,
	UsbProblem
} from './usb-export-types';

export { applyOutcomeUnknown } from './usb-export-apply-outcomes';

export {
	checkPlanEnvelope,
	describeUsbProblem,
	malformedReadbackFields,
	malformedReceiptFields,
	mismatchedReadbackEvidence,
	parseTrackIds
} from './usb-export-envelope';

export {
	NO_VOLUME_UUID,
	exportTargets,
	nextEjectWatch,
	pickedStickGone,
	planMatchesTarget,
	stickActionBlocker
} from './usb-export-targets';

subscribeQuitConfirmOpen(() => closeForQuitConfirm(isQuitConfirmOpen()));

export {
	closeForQuitConfirm,
	closeUsbExport,
	countUsbExportScreenMount,
	followEjectNotice,
	forgetVanishedTarget,
	openUsbExport,
	openUsbExportForPlaylist,
	refuseNavigationWhileUsbBusy,
	resetUsbExportPlan,
	usbExport,
	usbExportBusy,
	usbExportScreenMounted
} from './usb-export-state.svelte';

export { ejectUsbStick, planUsbExport, writeUsbExport } from './usb-export-workflow.svelte';
