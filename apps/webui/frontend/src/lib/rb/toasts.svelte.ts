/**
 * Performance-route toast announcements for assistive tech (issue #12948).
 *
 * The app-wide toast tray stays visual; this module mirrors performance-critical
 * toasts into one stable live region on `/performance`.
 */
import type { Toast } from '$lib/stores.svelte';

export type PerformanceToastStatus = 'terminal-failure' | 'recoverable-failure' | 'confirmation';

export type PerformanceToastAnnouncement = {
	readonly status: PerformanceToastStatus;
	readonly role: 'alert' | 'status';
	readonly ariaLive: 'assertive' | 'polite';
	readonly message: string;
	readonly logId: string;
};

const PERFORMANCE_COMMAND_FAILED = /performance command failed/i;
const OUTPUT_RESTORED = /^(audio|headphone) output restored/i;
const PERFORMANCE_CONFIRMATION = /(restored|re-bound|reconnected)/i;

type ToastLike = Pick<Toast, 'kind' | 'headline' | 'message' | 'groupKey'>;

function isPerformanceControlToast(toast: ToastLike): boolean {
	if (toast.groupKey?.startsWith('performance:') === true) return true;
	return (
		PERFORMANCE_COMMAND_FAILED.test(toast.message) ||
		PERFORMANCE_COMMAND_FAILED.test(toast.headline)
	);
}

/** Classify a toast for the performance live region, or null when it is out of scope. */
export function classifyPerformanceToast(toast: ToastLike): PerformanceToastStatus | null {
	if (toast.kind === 'error' && isPerformanceControlToast(toast)) {
		return 'terminal-failure';
	}
	if (toast.kind === 'warn' && isPerformanceControlToast(toast)) {
		return 'recoverable-failure';
	}
	if (toast.kind === 'info') {
		const text = `${toast.headline} ${toast.message}`;
		if (OUTPUT_RESTORED.test(toast.headline) || OUTPUT_RESTORED.test(toast.message)) {
			return 'confirmation';
		}
		if (PERFORMANCE_CONFIRMATION.test(text)) {
			return 'confirmation';
		}
	}
	return null;
}

/** Stable assistive-technology semantics for one performance status message. */
export function buildPerformanceToastAnnouncement(
	toast: Pick<Toast, 'kind' | 'headline' | 'message' | 'groupKey' | 'logId'>
): PerformanceToastAnnouncement | null {
	const status = classifyPerformanceToast(toast);
	if (status === null) return null;
	const role = status === 'terminal-failure' ? 'alert' : 'status';
	const ariaLive = status === 'terminal-failure' ? 'assertive' : 'polite';
	return { status, role, ariaLive, message: toast.headline, logId: toast.logId };
}

export const performanceToastAnnouncement = $state<{
	current: PerformanceToastAnnouncement | null;
}>({
	current: null
});

const _announced = new Set<string>();

/** Publish the latest performance toast the live region has not announced yet. */
export function syncPerformanceToastAnnouncements(items: readonly Toast[]): void {
	for (let index = items.length - 1; index >= 0; index -= 1) {
		const toast = items[index];
		const built = buildPerformanceToastAnnouncement(toast);
		if (built === null) continue;
		const key = `${built.logId}:${toast.count}`;
		if (_announced.has(key)) return;
		_announced.add(key);
		performanceToastAnnouncement.current = built;
		return;
	}
}

export function _resetPerformanceToastAnnouncementsForTests(): void {
	performanceToastAnnouncement.current = null;
	_announced.clear();
}
