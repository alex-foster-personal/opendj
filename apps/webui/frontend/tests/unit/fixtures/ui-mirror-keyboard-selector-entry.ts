/**
 * Shared-graph entry for the UI mirror's keyboard selector projection test (#15893).
 *
 * `loadTypeScriptModule` bundles each entry independently, so the selector provider
 * and `buildUiMirror` must come from one bundle; a provider set on a separate copy
 * of the keyboard handle would not reach the mirror.
 */
export { buildUiMirror } from '$lib/rb/ui-mirror';
export {
	readKeyboardSelection,
	setKeyboardSelectorProvider
} from '$lib/keyboard/keyboard-agent-handle';
