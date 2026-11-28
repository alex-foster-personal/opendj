/** Test-only boot scheduler: runs deferred tasks immediately. */
export const BOOT_QUIET_MS = 0;
export const BOOT_HARD_CEILING_MS = 0;
export const DECK_LOAD_YIELD_MAX_MS = 0;

export const bootScheduler = {
	defer(_label: string, task: () => void) {
		task();
	},
	deckLoadStarted() {
		return () => {};
	},
	listingWalkStarted() {
		return () => {};
	},
	start() {
		return () => {};
	}
};
