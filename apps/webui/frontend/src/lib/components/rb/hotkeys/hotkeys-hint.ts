import type { SetupStatus } from '$lib/setup/setup-api';

export const HOTKEYS_HINT_SEEN_KEY = 'opendj.hotkeys-hint.seen';

export function shouldShowHotkeysHint(
	status: Pick<SetupStatus, 'should_show_wizard' | 'dev_mode'> | null,
	seen: boolean
): boolean {
	return status?.should_show_wizard === false && status.dev_mode === false && seen === false;
}

/** Storage failure suppresses this optional hint, including write-denied private mode. */
export function hotkeysHintSeen(): boolean {
	try {
		const storage = globalThis.localStorage;
		const value = storage.getItem(HOTKEYS_HINT_SEEN_KEY);
		if (value === '1') return true;
		// Probe the same key without consuming the hint. No second storage key is needed.
		storage.setItem(HOTKEYS_HINT_SEEN_KEY, value ?? '0');
		return false;
	} catch {
		return true;
	}
}

export function markHotkeysHintSeen(): void {
	try {
		globalThis.localStorage.setItem(HOTKEYS_HINT_SEEN_KEY, '1');
	} catch {
		// The caller still hides the pill if storage becomes unavailable after mounting.
	}
}
