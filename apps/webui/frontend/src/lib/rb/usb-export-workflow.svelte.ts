import { usbExportRoutes } from '$lib/rb/api-writeback';
import { refreshUsbVolumes, usbRefreshSeq, usbTracker } from '$lib/rb/usb-tracker.svelte';
import type { components } from '../api-types';

import { SPENT_AFTER_WRITE, applyOutcomeUnknown } from './usb-export-apply-outcomes';
import {
	checkPlanEnvelope,
	describeUsbProblem,
	malformedReadbackFields,
	malformedReceiptFields,
	mismatchedReadbackEvidence,
	parseTrackIds,
	usbEjectUnconfirmedProblem
} from './usb-export-envelope';
import {
	_begin,
	_clearTargetKeepingResult,
	_end,
	_owns,
	_refuseWhileBusy,
	followEjectNotice,
	usbExport
} from './usb-export-state.svelte';
import { exportTargets, planMatchesTarget, stickActionBlocker } from './usb-export-targets';
import type { UsbExportReadback } from './usb-export-types';

type UsbExportReceipt = components['schemas']['ReceiptModel'];

export async function planUsbExport(): Promise<void> {
	if (usbExport.busy !== null) {
		_refuseWhileBusy();
		return;
	}
	usbExport.problem = null;
	usbExport.readback = null;
	usbExport.plan = null;
	if (usbExport.targetPath === null || usbExport.targetId === null) {
		usbExport.problem = { code: 'target_missing', message: 'Pick a USB stick to write to.' };
		return;
	}
	if (stickActionBlocker(usbExport.targetId) !== null) {
		usbExport.problem = {
			code: 'target_unverifiable',
			message: `Check plan is ${stickActionBlocker(usbExport.targetId)}.`
		};
		return;
	}
	if (usbExport.templatePath.trim() === '') {
		usbExport.problem = {
			code: 'template_missing',
			message: 'Give the path of a rekordbox-made exportLibrary.db to build from.'
		};
		return;
	}
	const ids = parseTrackIds(usbExport.trackIdsText);
	if (!Array.isArray(ids)) {
		usbExport.problem = ids;
		return;
	}
	const name = usbExport.playlistName.trim();
	if (name === '' && ids.length > 0) {
		usbExport.problem = {
			code: 'playlist_name_missing',
			message: 'Name the playlist those tracks go in.'
		};
		return;
	}
	const token = _begin('plan', 'Checking the plan');
	if (token === null) return;
	usbExport.step = 'planning';
	const targetRoot = usbExport.targetPath;
	const targetId = usbExport.targetId;
	try {
		const answer = await usbExportRoutes.plan({
			template_path: usbExport.templatePath.trim(),
			target_root: targetRoot,
			playlists: name === '' ? [] : [{ name, track_ids: ids }],
			track_updates: []
		});
		if (!_owns(token)) return;
		const plan = checkPlanEnvelope(answer);
		if (!('plan_id' in plan)) {
			usbExport.problem = plan;
			usbExport.step = 'edit';
			return;
		}
		if (
			usbExport.targetPath !== targetRoot ||
			usbExport.targetId !== targetId ||
			!planMatchesTarget(plan, targetId, targetRoot)
		) {
			// The stick was pulled or another was picked while the plan ran;
			// the screen could not reset a busy plan, so drop it here.
			usbExport.problem = {
				code: 'target_changed',
				message:
					'The stick changed while the plan was checked. Pick the stick and check the plan again.'
			};
			usbExport.step = 'edit';
			return;
		}
		usbExport.plan = plan;
		usbExport.step = 'planned';
	} catch (exc) {
		if (!_owns(token)) return;
		usbExport.problem = describeUsbProblem(exc);
		usbExport.step = 'edit';
	} finally {
		_end(token);
	}
}

/** Apply the reviewed plan, then read it back. Only a readback with
 * `verified: true` reaches 'done'; anything else is a problem on screen. */
export async function writeUsbExport(): Promise<void> {
	const plan = usbExport.plan;
	if (plan === null) return;
	const token = _begin('write', `Writing to ${plan.volume_label}`);
	if (token === null) return;
	usbExport.problem = null;
	usbExport.step = 'writing';
	try {
		const receipt: UsbExportReceipt = await usbExportRoutes.apply({
			plan,
			confirmation: plan.plan_id
		});
		if (!_owns(token)) return;
		const badReceipt = malformedReceiptFields(receipt);
		if (badReceipt.length > 0) {
			// A 200 means the write ran, so the plan is spent; a receipt that is
			// not ReceiptModel's is not forwarded to /readback (Codex 4350964742).
			usbExport.problem = {
				code: 'written_receipt_malformed',
				message: `The stick was written but the daemon's write receipt is malformed (${badReceipt.join(', ')}), so it was not read back.`
			};
			usbExport.plan = null;
			usbExport.step = 'edit';
			return;
		}
		let readback: UsbExportReadback;
		try {
			readback = await usbExportRoutes.readback({ plan, receipt });
		} catch (exc) {
			if (!_owns(token)) return;
			// The write landed; only the check failed. Say so, and drop the plan:
			// writing it again would only be refused as a non-empty stick.
			const why = describeUsbProblem(exc);
			usbExport.problem = {
				code: 'written_readback_failed',
				message: `The stick was written (${receipt.output_relative_path}) but reading it back failed: ${why.code}: ${why.message}`
			};
			usbExport.plan = null;
			usbExport.step = 'edit';
			return;
		}
		if (!_owns(token)) return;
		// Literal true only: a malformed answer with a truthy non-boolean
		// (the string "false") must not read as verified (Codex 4350696747),
		// and neither may a read-back whose other fields are not ReadbackModel's
		// (Codex 4350837630).
		const malformed = malformedReadbackFields(readback);
		const mismatched =
			malformed.length > 0 ? [] : mismatchedReadbackEvidence(plan, receipt, readback);
		if (
			receipt.verified !== true ||
			readback.verified !== true ||
			malformed.length > 0 ||
			mismatched.length > 0
		) {
			// The write landed, so the plan is spent: writing it again would only
			// be refused as a non-empty stick and bury this warning.
			usbExport.problem = {
				code: 'readback_unverified',
				message:
					malformed.length > 0
						? `The stick was written but the read-back answer is malformed (${malformed.join(', ')}), so nothing is verified.`
						: mismatched.length > 0
							? `The stick was written but the read-back describes another write (${mismatched.join(', ')} differ from the reviewed plan), so nothing is verified.`
							: 'The stick was written but reading it back did not match the plan.'
			};
			usbExport.plan = null;
			usbExport.step = 'edit';
			return;
		}
		usbExport.readback = readback;
		usbExport.step = 'done';
	} catch (exc) {
		if (!_owns(token)) return;
		const why = describeUsbProblem(exc);
		if (SPENT_AFTER_WRITE.has(why.code)) {
			// The daemon refused after it wrote: the plan is spent, and its own
			// code and sentence say what was left on the stick (Sol P1 4349117035).
			usbExport.problem = why;
			usbExport.plan = null;
			usbExport.step = 'edit';
			return;
		}
		if (applyOutcomeUnknown(exc)) {
			// No answer, or the daemon failed mid-request: the write may have
			// started. Retire the plan so it cannot be written again blind.
			usbExport.problem = {
				code: 'write_outcome_unknown',
				message: `The write to ${plan.volume_label} may have started before it failed (${why.code}: ${why.message}). Check the stick, then plan again.`
			};
			usbExport.plan = null;
			usbExport.step = 'edit';
			return;
		}
		usbExport.problem = why;
		usbExport.step = 'planned';
	} finally {
		_end(token);
	}
}

/** Ejects the stick the caller picked: `volumeId` is its listing id, and the
 * daemon refuses when the volume now mounted at `mountPath` is another one. */
export async function ejectUsbStick(mountPath: string, volumeId: string): Promise<void> {
	const token = _begin('eject', `Ejecting ${mountPath}`);
	if (token === null) return;
	usbExport.ejecting = mountPath;
	usbExport.ejectNotice = null;
	usbExport.ejectWatch = null;
	usbExport.ejectProblem = null;
	// Taken before the request goes out: a refresh started while the eject
	// runs can land first and list a replacement, which must neither join
	// `others` nor be skipped as too old (Sol P1 4349545524).
	const sinceSeq = usbRefreshSeq();
	const others = exportTargets(usbTracker.volumes, usbTracker)
		.map((v) => v.id)
		.filter((id) => id !== volumeId);
	let ejected = false;
	try {
		const body: unknown = await usbExportRoutes.eject(mountPath, volumeId);
		if (!_owns(token)) return;
		const unconfirmed = usbEjectUnconfirmedProblem(body, mountPath);
		if (unconfirmed !== null) {
			usbExport.ejectProblem = unconfirmed;
			return;
		}
		const confirmed = body as { name: string; message: string; mount_path: string };
		usbExport.ejectNotice = `${confirmed.name} ejected. You can pull it out.`;
		usbExport.ejectWatch = { id: volumeId, others, sinceSeq, afterSeq: usbRefreshSeq() };
		// The listing already on screen may come from a refresh that ran
		// alongside the eject; judge it now rather than at the next one.
		followEjectNotice(usbTracker.volumes, usbTracker);
		if (usbExport.targetPath === mountPath) _clearTargetKeepingResult();
		ejected = true;
	} catch (exc) {
		if (!_owns(token)) return;
		usbExport.ejectProblem = describeUsbProblem(exc);
	} finally {
		if (_owns(token)) usbExport.ejecting = null;
		_end(token);
	}
	// The stick is already safe to pull, so the rescan that drops it from the
	// list runs after the slot is released: a slow or stalled scan cannot keep
	// the screen locked on "keep it plugged in" (Codex P2 4287034882).
	if (ejected) void refreshUsbVolumes();
}
