/**
 * MIXUX-15653: open state of the Levels modal (per channel auto gain, meter
 * red anchor R, master ceiling M), opened from the arrow beside the top bar
 * speaker or a right-click on the speaker. UI state only. A click and an
 * agent's drawer_open / drawer_close {drawer: 'levels'} take the same path.
 */
export const levelsModal = $state({ open: false });

export function setLevelsModalOpen(open: boolean): void {
	levelsModal.open = open;
}
