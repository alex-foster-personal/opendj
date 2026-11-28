// One bundle for the SPACE reverb variant tests (#10078), so the live state, the channel graph and
// the variant prefs share module instances.
export * as pure from '$lib/rb/color-fx';
export * as graph from '$lib/rb/color-fx-graph';
export * as reverbVariants from '$lib/rb/reverb-variants';
export * as live from '$lib/rb/color-fx.svelte';
export * as channel from '$lib/rb/deck-channel-graph';
export * as prefs from '$lib/rb/prefs.svelte';
export * as impulse from '$lib/rb/space-impulse';
export * as fdn from '$lib/rb/reverb-fdn';
export * as spaceFdn from '$lib/rb/space-fdn';
