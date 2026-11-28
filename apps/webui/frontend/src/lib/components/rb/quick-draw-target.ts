/**
 * Which right-clicks the quick-draw menu takes over (parity matrix row 30).
 *
 * Quick-draw owns right-click inside a `.perf-root` surface and on the
 * root-mounted Cmd K bar (#9467), so it cancels the browser's own menu there.
 * A text field is the exception: a right-click in the library search box or any
 * other input keeps the platform edit menu (Cut, Copy, Paste, Select All), from
 * the desktop shell or from the browser.
 *
 * [if] a right-click lands on a deck, row or waveform in .perf-root [then]
 *   quick-draw claims it [else stop]
 * [if] a right-click lands on a Cmd K row in the root-mounted command bar [then]
 *   quick-draw claims it [else stop]
 * [if] a right-click lands in a text input, textarea or contenteditable inside
 *   .perf-root [then] quick-draw leaves it to the edit menu [else stop]
 */
import { isTextEntryTarget } from '$lib/keyboard/text-entry-target';

export function quickDrawClaimsContextMenu(target: Element): boolean {
	const onCommandBarTrackRow = target.closest('[data-testid="command-bar-row"]') !== null;
	const onPerf = target.closest('.perf-root') !== null;
	if (!onCommandBarTrackRow && !onPerf) return false;
	return !isTextEntryTarget(target);
}
