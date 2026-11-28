/**
 * Readable position for the waveform seek slider (A11Y-02): a screen reader
 * hears "1:23 of 4:56", not the raw millisecond `aria-valuenow`.
 */

import { formatMsAsClock } from '$lib/rb/unexpected-pause';

/** `<position> of <duration>`, the position clamped into 0..duration; `no track loaded` without one. */
export function waveSeekValueText(positionMs: number, durationMs: number | null): string {
	if (durationMs === null || !Number.isFinite(durationMs) || durationMs < 0)
		return 'no track loaded';
	const position = Number.isFinite(positionMs) ? Math.min(Math.max(positionMs, 0), durationMs) : 0;
	return `${formatMsAsClock(position)} of ${formatMsAsClock(durationMs)}`;
}
