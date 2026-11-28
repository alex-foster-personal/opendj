/**
 * #11168 (refs #328): agentic USB stick check (read-only) and the warning-gated fix.
 * Skill: private-path-redacted/ + private-path-redacted/.
 * The server enforces every gate itself; these flags only keep the UI honest.
 */
import type { components } from '$lib/api-types';
import { ApiError, api, unwrap } from '../api/rb-http';

export type UsbAgentCheckReport = components['schemas']['AgentCheckOut'];
export type UsbAgentFixProposal = components['schemas']['AgentFixOut'];

export type UsbAgentCheckState =
	| { state: 'idle' }
	| { state: 'running' }
	| { state: 'busy' }
	| { state: 'error'; message: string }
	| { state: 'done'; report: UsbAgentCheckReport; fix?: UsbAgentFixProposal; fixError?: string };

/** Sent only after the warning modal is confirmed; the same phrase the skill names. */
export const USB_FIX_CONFIRMATION_PHRASE = 'yes i understand';

export const usbAgentCheck = $state<{
	byVolume: Record<string, UsbAgentCheckState>;
	fixWarningConfirmed: Record<string, boolean>;
}>({ byVolume: {}, fixWarningConfirmed: {} });

/** The fix button is enabled only for a finished check, a confirmed warning and an idle stick. */
export function fixControlEnabled(
	check: UsbAgentCheckState | undefined,
	warningConfirmed: boolean,
	volumeBusy: boolean
): boolean {
	return check?.state === 'done' && check.report.fix_available && warningConfirmed && !volumeBusy;
}

function errorMessage(exc: unknown): string {
	if (exc instanceof ApiError) return `HTTP ${exc.status}`;
	return exc instanceof Error ? exc.message : String(exc);
}

function setCheck(volumeId: string, next: UsbAgentCheckState): void {
	usbAgentCheck.byVolume = { ...usbAgentCheck.byVolume, [volumeId]: next };
}

export async function runUsbAgentCheck(volumeId: string): Promise<void> {
	usbAgentCheck.fixWarningConfirmed = { ...usbAgentCheck.fixWarningConfirmed, [volumeId]: false };
	setCheck(volumeId, { state: 'running' });
	try {
		const report = await unwrap(
			api.POST('/api/v1/usb-export/agent-check', { body: { volume_id: volumeId } })
		);
		setCheck(volumeId, { state: 'done', report });
	} catch (exc) {
		if (exc instanceof ApiError && exc.status === 409) {
			setCheck(volumeId, { state: 'busy' });
			return;
		}
		setCheck(volumeId, { state: 'error', message: errorMessage(exc) });
	}
}

export function confirmUsbFixWarning(volumeId: string): void {
	usbAgentCheck.fixWarningConfirmed = { ...usbAgentCheck.fixWarningConfirmed, [volumeId]: true };
}

export async function runUsbAgentFix(volumeId: string): Promise<void> {
	const check = usbAgentCheck.byVolume[volumeId];
	if (check?.state !== 'done' || !usbAgentCheck.fixWarningConfirmed[volumeId]) {
		throw new Error('usb agent fix needs a finished check and a confirmed warning');
	}
	try {
		const fix = await unwrap(
			api.POST('/api/v1/usb-export/agent-fix', {
				body: {
					volume_id: volumeId,
					check: check.report,
					confirmation: USB_FIX_CONFIRMATION_PHRASE
				}
			})
		);
		setCheck(volumeId, { state: 'done', report: check.report, fix });
	} catch (exc) {
		setCheck(volumeId, { state: 'done', report: check.report, fixError: errorMessage(exc) });
	}
}
