/**
 * One bundle for the reveal key test (#14912): the sampler's reveal key listener, the
 * technically-working Option reveal and the Right Option large library, as /performance
 * installs them, sharing one sampler store and one tech-mode state.
 */
export { installSamplerRevealKey, sampler } from '$lib/player/sampler/sampler-store.svelte';
export { installTechnicallyWorkingHotkeys } from '$lib/rb/technically-working-hotkeys';
export { installLargeLibraryHotkey } from '$lib/rb/large-library-hotkey';
export {
	isOptRevealActive,
	resetTechnicallyWorkingStateForTests,
	setTechModeActive
} from '$lib/rb/technically-working.svelte';
export { samplerKeyAction, samplerKeyDown, samplerKeyUp } from '$lib/player/sampler/sampler-keys';
export { isSamplerReveal, nextRevealHeld, revealOpen } from '$lib/player/sampler/sampler-reveal';
export { sent } from './sampler-reveal-stub-ipc';
