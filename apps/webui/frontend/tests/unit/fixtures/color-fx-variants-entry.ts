// One bundle for the color-knob and echo variant tests (#10063, #10067), so the live state, the
// channel graph and the variant prefs share module instances.
export * as pure from '$lib/rb/color-fx';
export * as graph from '$lib/rb/color-fx-graph';
export * as variants from '$lib/rb/color-fx-variants';
export * as live from '$lib/rb/color-fx.svelte';
export * as channel from '$lib/rb/deck-channel-graph';
export * as prefs from '$lib/rb/prefs.svelte';
export * as echoVariants from '$lib/rb/fx/echo-variants';
export * as kernel from '$lib/rb/fx/echo-kernel';
