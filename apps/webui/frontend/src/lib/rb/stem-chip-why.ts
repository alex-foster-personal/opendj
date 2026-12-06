/**
 * Why a deck's stem chips are inert when the track has no stems yet, and what
 * to press (alpha.3 walk, Sat 5 Dec 2026: "VOCAL stem mute deck 1" on a track
 * never separated was disabled and said nothing about SEPARATE).
 *
 *   A disabled stem chip on a track with no stems names the button that makes them.
 *       [if] the track has no stems and SEPARATE can be pressed [then] the chips say "No stems yet: press SEPARATE"
 *       [if] a separation is already queued or running [then] the chips say so and that they work when it ends
 *       [if] separation cannot start here [then] the chips carry the separate button's reason
 *       [if] the row has no separate button (the mixer strip) [then] the chips point at the deck's SEPARATE
 *       [if] the stems are ready, loading, failed or switched off [then] no "No stems yet" text [else stop]
 */
import type { SeparateActionView } from './stem-separate-view';
import type { StemStatusName } from './stem-status';

const IN_FLIGHT = new Set(['STARTING', 'QUEUED', 'SEPARATING', 'CHECKING STEMS']);

export function noStemsChipWhy(
	status: StemStatusName,
	separate: SeparateActionView | null
): string | null {
	if (status !== 'none') return null;
	if (separate === null) return 'No stems yet: press SEPARATE on the deck';
	if (!separate.disabled) return `No stems yet: press ${separate.label}`;
	if (IN_FLIGHT.has(separate.label)) {
		return `No stems yet: ${separate.label.toLowerCase()} now; the stem buttons work when it finishes`;
	}
	return `No stems yet. ${separate.tip}`;
}
