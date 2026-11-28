/**
 * Stand-in for $lib/rb/live-transport-watch.svelte in unit bundles.
 *
 * The unit bundler has no $effect rune, and startAppInstruments now boots the
 * variant-pick dwell watcher (#15402) through this module, so app-init tests
 * alias it here: the watcher reports "not live" once and stops as a no-op.
 */
export function watchLiveTransport(onChange) {
	onChange(false);
	return () => {};
}
