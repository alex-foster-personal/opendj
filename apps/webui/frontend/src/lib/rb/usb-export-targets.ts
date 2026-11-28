import type { UsbExportPlan, UsbProblem, EjectWatch } from './usb-export-types';
import type { UsbDiscoveryState, UsbVolumeKnown } from '$lib/rb/usb-tracker.svelte';

/** The volumes the screen lists: present USB sticks, music or not. A blank
 * disposable stick is exactly an export target, and the tracker folds a
 * blank stick away as "not music", so the music verdict is not used here.
 * Nothing is listed unless discovery is healthy NOW: before this session's
 * first scan (`scannedAt` null) every `present` flag is last session's, and
 * once a later poll finds discovery unavailable or unreachable the last good
 * scan is stale. Either way a Write or Eject could hit a stick that is gone,
 * or another stick now at the same mount path. */
export function exportTargets(
	volumes: readonly UsbVolumeKnown[],
	tracker: { scannedAt: number | null; discovery: UsbDiscoveryState }
): UsbVolumeKnown[] {
	if (tracker.scannedAt === null || tracker.discovery !== 'ok') return [];
	return volumes.filter(
		(v) =>
			v.present === true &&
			v.role === 'usb_stick' &&
			// The scanner calls removable media on any bus a stick (an SD card in
			// a reader); export and eject both refuse a bus other than USB, so
			// only a listing that says USB is offered (Sol P1 4350543033).
			v.protocol === 'USB' &&
			v.simulated !== true &&
			typeof v.mount_path === 'string' &&
			v.mount_path !== ''
	);
}

/** True only when a healthy scan proves the picked stick is gone: discovery
 * answered ok this session and lists no present stick with that id at that
 * path. An outage (unknown, unavailable, unreachable) proves nothing, so the
 * pick and any result on screen stay put while the actions are disabled. */
export function pickedStickGone(
	volumes: readonly UsbVolumeKnown[],
	tracker: { scannedAt: number | null; discovery: UsbDiscoveryState },
	targetPath: string,
	targetId: string | null
): boolean {
	if (tracker.scannedAt === null || tracker.discovery !== 'ok') return false;
	return !exportTargets(volumes, tracker).some(
		(v) => v.id === targetId && v.mount_path === targetPath
	);
}

/** The eject watch after one listing: null ends the notice. Only a healthy
 * listing requested after the eject was sent counts: an outage lists nothing
 * and proves nothing. The ejected stick counts only in a listing requested
 * after the eject answered, because the daemon drops its scan cache on a
 * proven eject before it answers, so only a later request is sure to read the
 * sticks as they are now. */
export function nextEjectWatch(
	watch: EjectWatch,
	volumes: readonly UsbVolumeKnown[],
	tracker: { scannedAt: number | null; discovery: UsbDiscoveryState; listingSeq: number }
): EjectWatch | null {
	if (
		tracker.scannedAt === null ||
		tracker.discovery !== 'ok' ||
		tracker.listingSeq <= watch.sinceSeq
	)
		return watch;
	const answered = tracker.listingSeq > watch.afterSeq;
	const ids = exportTargets(volumes, tracker).map((v) => v.id);
	return ids.some((id) => (id === watch.id ? answered : !watch.others.includes(id))) ? null : watch;
}

export const NO_VOLUME_UUID =
	'not offered: the USB scan has no volume UUID for this stick, so Open DJ cannot prove a plan or an eject reaches this stick and not another one at the same path; eject it from the Finder';

/** Why Check plan, Write and Eject are not offered for a listed stick, or
 * null when they are. Every one of them is checked against the stick's volume
 * UUID: a listing id without one (the scanner's `path:` fallback) gives a plan
 * `planMatchesTarget` always discards and an eject the daemon always refuses
 * with eject_identity_unverifiable, so the stick stays listed but its actions
 * are disabled with this reason (Sol P1 4398681354). */
export function stickActionBlocker(volumeId: string | null): string | null {
	return volumeId !== null && volumeId.startsWith('vol:') && volumeId.length > 'vol:'.length
		? null
		: NO_VOLUME_UUID;
}

/** True when a plan was built for the picked stick: its volume UUID is the
 * one in the listing id the user picked, and its target_root is the mount the
 * user picked. Another stick that mounted at the same path while the plan ran
 * gives a plan for a device nobody chose; a stale or version-skewed answer for
 * the same UUID at another root would arm a Write the apply route runs against
 * that other mount, which for two cloned sticks is the one not picked (Codex
 * 4352307431). */
export function planMatchesTarget(
	plan: Pick<UsbExportPlan, 'volume_uuid' | 'target_root'>,
	targetId: string | null,
	targetRoot: string
): boolean {
	if (targetId === null || !targetId.startsWith('vol:')) return false;
	const uuid = targetId.slice('vol:'.length);
	return (
		uuid !== '' && plan.volume_uuid === uuid && targetRoot !== '' && plan.target_root === targetRoot
	);
}
