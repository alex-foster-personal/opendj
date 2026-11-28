// One bundle for practice-session.test.mjs: the practice helper, IPC, engine and gig runtime must
// share module instances, or the session it starts is invisible to the dispatcher under test.
export { installPracticeSession } from '$lib/components/rb/practice/practice-session';
export {
	beginRustEngineClaimForPractice,
	ensureRustEngine,
	initRustMode,
	installEnsureRustEngineForTest,
	rustMode,
	ENGINE_PREF_KEY
} from '$lib/audio-engine/rust-mode.svelte';
export { installRustEngineClientForTest, releaseRustEngineConnection } from '$lib/audio-engine/rust-engine';
export { link } from '$lib/audio-engine/rust-link';
export { engine } from '$lib/rb/audio-engine.svelte';
export {
	activePerformanceCommandSession,
	claimPerformanceMount,
	currentPerformanceMount,
	dispatchPerformanceCommand,
	queryPerformanceState
} from '$lib/rb/performance-ipc.svelte';
export {
	gigRuntimeReleaseSettled,
	resetLibraryModeRuntimeForTest
} from '$lib/rb/library-mode-runtime';
