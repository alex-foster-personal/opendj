/** Shared-graph entry for fader-start.test.mjs: the dispatcher, the Fader Start store and the settings apply layer in one bundle. */
export * from '$lib/rb/performance-ipc.svelte';
export {
	FADER_START_STORAGE_KEY,
	faderStartAction,
	faderStartEnabled
} from '$lib/rb/fader-start.svelte';
export { applySettingChange, readSettingValue } from '$lib/settings/apply';
export { SETTINGS_CATALOG } from '$lib/settings/catalog';
