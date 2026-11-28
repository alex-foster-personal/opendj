/**
 * Rust engine mode: the performance page plays through `odj-audio` instead of
 * the in-page Web Audio engine (GSD phase 20, toward switch-over 20-07).
 *
 * Opt-in everywhere. Inside the Electron shell it was the default from Fri 9
 * Oct 2026; since Fri 13 Nov 2026 (#14905) Electron defaults to Web Audio
 * while the engine still refuses anything in `RUST_PARITY_REQUIRED`, and goes
 * back to Rust once that set is empty. Turn it on with `?engine=rust`
 * (remembered, in Electron by the shell) and off with `?engine=webaudio`.
 * `?engine_clock=wall` runs the engine without an output device, for CI and
 * headless boxes; the default is `device`.
 *
 * This module is what every page loads: the choice, the command sets, and the
 * mode's reactive state. The engine code itself (`rust-engine.ts`,
 * `rust-transport.ts`, `rust-link.ts`, `client.ts`) is imported only once the
 * mode is on, so pages that never use it do not download it.
 *
 * How it fits without rebuilding the page:
 *
 * - Every performance control already goes through the typed dispatcher in
 *   `performance-ipc.svelte.ts`. In this mode `_execute` hands audio commands
 *   to `executeInRustEngine` first. The engine speaks the same command names in
 *   the same 0..1 units, so most commands are forwarded as they are.
 * - The UI keeps reading the same stores (`deckStates`, `mixerState`). This
 *   module writes them: track, waveform, cues and grid from the same fetches
 *   the Web Audio load uses; playhead, play state, tempo, cue and loop from the
 *   engine's state feed; knob positions from each acknowledged command.
 * - `load` goes through `POST /api/v1/audio-engine/load`, so the engine gets
 *   the file and the beatgrid the waveform draws (own or rekordbox, per the
 *   analysis-source selection).
 *
 * - Beat sync, master election, quantize, CUE and hot-cue triggers are
 *   DECISIONS the page already makes with pure functions over our own
 *   beatgrids (`rust-sync.ts` names them). This mode makes the same decisions
 *   and sends the engine the result: a tempo ratio, a seek, a play.
 *
 * What the Rust engine does not do yet is refused, never faked: its own
 * commands it has not built (keylock, stems, the headphone cue bus) come back
 * `not_implemented` naming the plan that brings them, the engine lists them in
 * its hello so the page grays those controls out (`rustCommandUnsupported`),
 * and page features that are bound to Web Audio internals throw
 * `RUST_ENGINE_UNAVAILABLE` naming the command. Everything else (library,
 * panels, feedback, hot-cue editing, preview) runs on the page as before.
 */

import { isReplayBuild } from '$lib/odj/odj-mode';
import { beatFxRustRefusal } from '$lib/rb/beat-fx-unit';
import { colorFxRustRefusal } from '$lib/rb/color-fx.svelte';
import type { PerformanceCommand } from '$lib/rb/performance-ipc.svelte';
import {
	electronSaveAudioEngineChoice,
	electronSavedAudioEngineChoice,
	nativeShellKind
} from '$lib/shell/native-shell';
import { reportSettingSaveError } from '$lib/settings/setting-save-errors';

export const ENGINE_PREF_KEY = 'odj.audioEngine';

/** Commands the engine plays as the page sends them. The ones this build has
 * not made yet come back `not_implemented` naming the plan that brings them,
 * and the engine lists them in its hello (`rustMode.notBuilt`). */
export const FORWARDED: ReadonlySet<string> = new Set([
	'unload',
	'loop',
	'beat_loop',
	'beat_jump',
	'pitch_range',
	'master_tempo',
	'key_nudge',
	'trim',
	'eq',
	'filter',
	'fader',
	'assign',
	'crossfader',
	'master_volume',
	'master_mute',
	// Engine commands for later plans (protocol.rs LATER).
	'stem_mute',
	'stem_solo',
	'stem_gain',
	'stem_eq_mode',
	'slip',
	'channel_cue',
	'headphone_mix',
	'headphone_level',
	'head_delay_ms',
	'output_mode',
	'headphone_output_select',
	'headphone_master_select'
]);

/** Commands whose decisions the page makes on its own beatgrids (the same pure
 * functions the Web Audio engine uses), sending the engine the outcome. */
export const PAGE_DECIDED: ReadonlySet<string> = new Set([
	'play',
	'cue',
	'seek',
	'tempo',
	'beat_sync',
	'sync_mode',
	'master',
	'quantize',
	'quantize_grid',
	'key_sync',
	'key_shift'
]);

/** Every command this mode takes from the page. Hot-cue save, clear, restore
 * and trigger stay the page's own and reach the engine through
 * `rustHotCueDriver`; preview plays on the page's own preview player. */
export const ENGINE_COMMANDS: ReadonlySet<string> = new Set([
	'load',
	...FORWARDED,
	...PAGE_DECIDED
]);

/** Page features whose implementation reaches into the Web Audio engine's
 * own clock, buffers or devices. Refused by name in this mode. */
export const WEB_AUDIO_ONLY: ReadonlySet<string> = new Set([
	// DECKMOVE-01: the audio-clock start and fader handover are Web Audio automation (native follow-up).
	'deck_move',
	// STEMPERF-11663: the per-stem FX send is a Web Audio graph feature, like colour FX.
	'stem_fx_send',
	// DECKUX-16907: REV plays a reversed copy of the decoded mix through a Web Audio voice; the native engine has no reverse yet.
	'reverse',
	'loop_interval_mode',
	'loop_interval_base',
	'safety_loop_save',
	'safety_loop_arm',
	'safety_loop_clear',
	'stem_load',
	// Separation ends in a stem_load this mode refuses, so its result could
	// never play here; it must not start paid GPU work either (Codex on #6819).
	'stem_separate',
	'headphone_outputs_refresh',
	'headphone_output_acquire',
	'headphone_input_select',
	'headphone_booth_level',
	'headphone_booth_select',
	'headphone_calibrate',
	'headphone_calibrate_abort',
	'headphone_alignment_mode',
	'headphone_calibration_probe',
	'master_delay_ms',
	'auto_play_next_arm',
	'auto_play_next_cancel',
	'auto_play_decide_now',
	'rescue_resume',
	'rescue_stop_all',
	// DECKUX-6794 J1: the snapped jump plans on the page engine's clock first.
	'grid_jump',
	// Issue #10263: the section jump plans on the page engine's clock and phrases too.
	'section_jump',
	// DECKUX-10478: the pending LOOP IN point and RELOOP memory are page-engine deck state; native port is a follow-up.
	'loop_in',
	'loop_out',
	'reloop',
	// Issue #10111: the MIC channel is a Web Audio input on the page engine's master bus.
	'mic',
	// Issue #10113: TALK OVER ducks the page engine's master sum.
	'mic_talkover',
	// Issue #16037 (PR #15847 review): master cue, mono split, master mono and the attenuator are
	// Web Audio graph stages; native port is a follow-up.
	'master_cue',
	'headphone_mono_split',
	'master_mono',
	'master_attenuator',
	// CUES-10013: the page engine owns the cue point and the memory cue pick.
	'memory_cue_call',
	// DECKUX-16904: CUE hold composes page-engine pressCue / play; native port is a follow-up.
	'cue_hold',
	// GRIDEDIT-6235: the native engine keeps the grid it was given at load, so a
	// live edit would move the waveform but not beat jump or beat loops.
	'grid_edit',
	// COLORFX-05: SPACE / ECHO are Web Audio nodes; the engine has the FILTER only.
	'color_fx',
	// FXTRANS-01: echo out is Web Audio automation on the color graph.
	'echo_out',
	// FXROLL-01: a roll forces SLIP, which the Rust engine has not built (protocol.rs LATER).
	'roll',
	// BEATFX-13: beat FX kernels play in Web Audio only (issue #9783).
	'beat_fx',
	'beat_fx_release'
]);

export type EngineChoice = 'webaudio' | 'rust';

/** Why the page runs the engine it runs: `?engine=`, a saved choice, or the shell's default. */
export type EngineChoiceSource = 'default' | 'url' | 'remembered';

/**
 * #14905 (the maintainer, Fri 13 Nov 2026: "tracks with stems don't show their options"):
 * commands the Rust engine must play before it is the Electron default again.
 * While it refuses any of these, Electron starts on Web Audio. Remove an entry
 * in the change that makes the engine play it; an empty set flips the default
 * back to Rust with no other edit. An explicit or saved choice always wins.
 */
export const RUST_PARITY_REQUIRED: ReadonlySet<string> = new Set([
	'stem_load',
	'stem_mute',
	'channel_cue',
	'headphone_output_acquire'
]);

export const rustMode = $state({
	enabled: false,
	clock: 'device' as 'device' | 'wall',
	status: 'off' as 'off' | 'starting' | 'connected' | 'error',
	error: null as string | null,
	/** What the connected engine build refuses (its hello). */
	notBuilt: [] as string[],
	/** Whether the engine reports key lock state (a build with the stretcher). */
	keyLock: false,
	/** This page has locked an engine. A later save does not switch it. */
	committed: false,
	/** Choice last saved for the next load. Null until a read or a write. */
	saved: null as EngineChoice | null,
	/** Why this page runs its engine (#14905). Null until the page commits. */
	source: null as EngineChoiceSource | null
});

/**
 * Whether a control that sends `type` does nothing in this mode, so the UI
 * renders it inert with the PARITY-TODO title instead of failing on press.
 * False whenever the Rust engine mode is off.
 */
export function rustCommandUnsupported(type: string): boolean {
	initRustMode();
	if (!rustMode.enabled) return false;
	if (WEB_AUDIO_ONLY.has(type)) return true;
	if (type === 'master_tempo') return !rustMode.keyLock;
	return FORWARDED.has(type) && rustMode.notBuilt.includes(type);
}

/** The saved engine is not the one this page already started, so it needs a reload. */
export function engineRestartNeeded(): boolean {
	if (!rustMode.committed || rustMode.saved === null) return false;
	const live: EngineChoice = rustMode.enabled ? 'rust' : 'webaudio';
	return rustMode.saved !== live;
}

/**
 * Where "Restart to load engine" goes from `href`: the same page without
 * `?engine=` when the URL carries one (it would outrank the saved choice),
 * else a plain reload. Pure, so the button and the agent bridge share it.
 */
export function engineRestartTarget(
	href: string
): { kind: 'assign'; href: string } | { kind: 'reload' } {
	const url = new URL(href);
	if (!url.searchParams.has('engine')) return { kind: 'reload' };
	url.searchParams.delete('engine');
	return { kind: 'assign', href: url.href };
}

/**
 * Reload so the saved engine actually starts. The Settings button and the
 * agent bridge (`window.__mdtAudioEngine.restartToLoad`) both call this, so an
 * agent restarts the page exactly as a click does (Sol P1, PR #6829). Refuses
 * when no restart is needed, rather than reloading a page for nothing.
 */
export function restartToLoadEngine(): void {
	if (typeof window === 'undefined') throw new Error('restartToLoadEngine: no page to restart');
	if (!rustMode.committed) {
		throw new Error(
			'restartToLoadEngine: this page runs no engine; the saved engine starts when the performance page loads'
		);
	}
	if (!engineRestartNeeded()) {
		throw new Error('restartToLoadEngine: the saved engine is already the one this page runs');
	}
	const target = engineRestartTarget(window.location.href);
	if (target.kind === 'assign') window.location.assign(target.href);
	else window.location.reload();
}

// The agent bridge over engineRestartNeeded() and restartToLoadEngine() lives
// in engine-bridge.ts, which the root layout loads eagerly on every route.

/**
 * The engine a page uses when nothing has chosen one: Web Audio in a browser
 * tab or the Tauri shell, and inside the Electron shell too until the Rust
 * engine plays every command in `parityRequired` (#14905), then Rust.
 */
export function defaultEngineChoice(
	scope: { readonly [key: string]: unknown } = globalThis,
	parityRequired: ReadonlySet<string> = RUST_PARITY_REQUIRED
): EngineChoice {
	if (nativeShellKind(scope) !== 'electron') return 'webaudio';
	return parityRequired.size === 0 ? 'rust' : 'webaudio';
}

/** Name what decides the engine: `?engine=`, else a saved choice, else the default. */
export function readEngineChoiceSource(search: string, stored: string | null): EngineChoiceSource {
	if (new URLSearchParams(search).has('engine')) return 'url';
	return stored === null ? 'default' : 'remembered';
}

/** Read the choice from `?engine=` (remembered), the remembered value, or the
 * shell's default when neither is set. */
export function readEngineChoice(
	search: string,
	stored: string | null,
	fallback: EngineChoice = 'webaudio'
): EngineChoice {
	const q = new URLSearchParams(search).get('engine');
	const v = q ?? stored;
	if (v === null) return fallback;
	if (v === 'webaudio') return 'webaudio';
	if (v === 'rust') return 'rust';
	throw new Error(`engine=${v} is not one of webaudio, rust`);
}

function _stored(): string | null {
	// The Electron engine binds a new port, so a new origin with empty storage,
	// each launch: the shell's saved choice is the one that survives a relaunch.
	const shell = electronSavedAudioEngineChoice();
	if (shell !== null) return shell;
	try {
		return window.localStorage?.getItem(ENGINE_PREF_KEY) ?? null;
	} catch {
		// Storage can be blocked; the URL still works.
		return null;
	}
}

/**
 * Remember the choice where the next load reads it: this origin's localStorage,
 * and in Electron the shell's disk, which outranks it. `onSaved` runs once the
 * choice is where the next load reads it: at once in a browser, after the
 * shell's acknowledgement in Electron. A shell save that fails is reported as a
 * settings save error and leaves the previous choice in force, so the page
 * never claims a choice the next launch would not use.
 */
function _remember(choice: EngineChoice, onSaved: () => void = () => {}): void {
	const saving = electronSaveAudioEngineChoice(choice);
	window.localStorage?.setItem(ENGINE_PREF_KEY, choice);
	if (saving === null) {
		onSaved();
		return;
	}
	saving.then(
		() => {
			// The preload's global is this document's snapshot; keep it current
			// so a read before the next load sees the saved choice.
			(globalThis as Record<string, unknown>).OPENDJ_AUDIO_ENGINE_CHOICE = choice;
			onSaved();
		},
		(error: unknown) => {
			reportSettingSaveError(
				`Audio engine choice not saved; the next launch keeps the previous engine: ${String(error)}`,
				error
			);
		}
	);
}

/** The engine the performance page uses on its next load (the setting). */
export function storedEngineChoice(): EngineChoice {
	if (typeof window === 'undefined') return 'webaudio';
	return readEngineChoice('', _stored(), defaultEngineChoice());
}

/** Choose the engine for the performance page's next load. A page already
 * playing keeps its engine: switching mid-set would cut the audio. */
export function setStoredEngineChoice(choice: EngineChoice): void {
	if (choice !== 'webaudio' && choice !== 'rust') {
		throw new Error(`audio_engine must be webaudio|rust, got ${String(choice)}`);
	}
	_remember(choice, () => {
		rustMode.saved = choice;
	});
}

let initialized = false;

/** Read the choice for this page. Runs once; later calls are no-ops. */
export function initRustMode(): void {
	if (initialized || typeof window === 'undefined') return;
	initialized = true;
	if (isReplayBuild()) {
		rustMode.enabled = false;
		rustMode.committed = false;
		rustMode.saved = 'webaudio';
		return;
	}
	const stored = _stored();
	// Test stand-ins for window often carry no location.
	const search = window.location?.search ?? '';
	const params = new URLSearchParams(search);
	const choice = readEngineChoice(search, stored, defaultEngineChoice());
	if (params.has('engine')) {
		try {
			_remember(choice);
		} catch {
			// Not remembered; this page still uses the choice.
		}
	}
	const clock = params.get('engine_clock');
	if (clock !== null && clock !== 'wall' && clock !== 'device') {
		throw new Error(`engine_clock=${clock} is not one of wall, device`);
	}
	rustMode.clock = clock ?? 'device';
	rustMode.enabled = choice === 'rust';
	rustMode.saved = choice;
	rustMode.source = readEngineChoiceSource(search, stored);
	rustMode.committed = true;
}

/** What `getState().engine_choice` reports to agents: the engine and why (#14905). */
export interface EngineChoiceSnapshot {
	/** The engine this page plays through. */
	effective: EngineChoice;
	/** What chose it: `?engine=`, a saved choice, or the default. */
	source: EngineChoiceSource;
	/** The engine this shell starts when nothing has chosen one. */
	default: EngineChoice;
	/** Commands the Rust engine must play before it is the Electron default again. */
	parity_required: string[];
}

/** Read the page's engine choice and its reason, committing the page first if needed. */
export function engineChoiceSnapshot(): EngineChoiceSnapshot {
	initRustMode();
	return {
		effective: rustMode.enabled ? 'rust' : 'webaudio',
		source: rustMode.source ?? 'default',
		default: defaultEngineChoice(),
		parity_required: [...RUST_PARITY_REQUIRED]
	};
}

/** How the dispatcher toasts; the mode's code keeps it for timers too. */
type RustToast = (message: string, kind: 'info' | 'warn' | 'error') => void;

let loading: Promise<typeof import('./rust-engine')> | null = null;

/** Routes that claim odj-audio while mounted; a release invalidates any in-flight connect. */
let rustEngineClaimSeq = 0;

export interface PracticeRustEngineClaim {
	/** Settled once the claim attempt finishes (success or failure). */
	readonly ready: Promise<void>;
	/** Idempotent; never throws. */
	release(): void;
}

/** Start the Rust engine for `/practice` when the saved choice is rust. */
export function beginRustEngineClaimForPractice(): PracticeRustEngineClaim {
	initRustMode();
	if (typeof window === 'undefined' || !rustMode.enabled) {
		return { ready: Promise.resolve(), release: () => {} };
	}
	const token = ++rustEngineClaimSeq;
	const ready = ensureRustEngine()
		.then((): void | Promise<void> => {
			if (token !== rustEngineClaimSeq) {
				return import('./rust-engine').then((engine) => engine.releaseRustEngineConnection());
			}
		})
		.catch(() => undefined);
	return {
		ready,
		release: () => {
			if (token !== rustEngineClaimSeq) return;
			rustEngineClaimSeq += 1;
			try {
				void import('./rust-engine').then((engine) => engine.releaseRustEngineConnection());
			} catch {
				// A failed claim leaves nothing connected; leaving must not throw.
			}
		}
	};
}

/** Load the mode's engine code (once) and let it take the hot-cue seam. */
async function loadRustEngineMode(
	toast: RustToast | null = null
): Promise<typeof import('./rust-engine')> {
	if (isReplayBuild()) {
		throw new Error('the Rust engine mode is disabled in a replay build');
	}
	loading ??= import('./rust-engine');
	const engine = await loading;
	engine.activateRustEngineMode(toast);
	return engine;
}

let ensureRustEngineForTest: (() => Promise<void>) | null = null;

/** Stand in for `ensureRustEngine` in unit tests. */
export function installEnsureRustEngineForTest(fn: (() => Promise<void>) | null): void {
	ensureRustEngineForTest = fn;
}

/** Connect (starting the engine if needed). Reused while the socket lives. */
export async function ensureRustEngine(): Promise<void> {
	if (ensureRustEngineForTest !== null) {
		await ensureRustEngineForTest();
		return;
	}
	let engine: typeof import('./rust-engine');
	try {
		engine = await loadRustEngineMode();
	} catch (e) {
		// The mode's code did not load (offline dev server, a stale build), so
		// the badge says why rather than sitting on "off".
		loading = null;
		rustMode.status = 'error';
		rustMode.error = `the Rust engine mode code did not load: ${e instanceof Error ? e.message : String(e)}`;
		throw e;
	}
	await engine.connectRustEngine();
}

/**
 * Run `command` on the Rust engine when this mode owns it.
 * Returns false when the command is the page's own (the caller runs it as usual).
 */
export async function executeInRustEngine(
	command: PerformanceCommand,
	toast: RustToast | null = null
): Promise<boolean> {
	initRustMode();
	if (!rustMode.enabled) return false;
	const type = command.type;
	if (WEB_AUDIO_ONLY.has(type)) {
		// BEATFX-13: a beat_fx that names an effect is refused by that effect's name (issue #9794).
		if (command.type === 'beat_fx' && command.effect !== undefined)
			throw new Error(beatFxRustRefusal(command.effect));
		throw new Error(
			`RUST_ENGINE_UNAVAILABLE: ${type} is not available with the Rust engine yet - see PARITY-TODO`
		);
	}
	if (command.type === 'filter') {
		// COLORFX-09: a SPACE / ECHO channel's knob is not a filter move; refuse it
		// by name rather than let the Rust FILTER play something else.
		const refusal = colorFxRustRefusal(command.deck);
		if (refusal !== null) throw new Error(refusal);
	}
	// Loaded before the page runs its own commands too: hot-cue triggers are
	// the page's, and must reach this mode's driver, not the Web Audio one.
	const engine = await loadRustEngineMode(toast);
	if (!ENGINE_COMMANDS.has(type)) return false;
	// KEYSHIFT-03: the Rust load contract has no key_shift field, so the load goes
	// without it; a shifted load then lands through the explicit key_nudge loop below.
	if (command.type === 'load' && command.key_shift !== undefined) {
		const { key_shift: _keyShift, ...unshiftedLoad } = command;
		await engine.executeRustCommand(unshiftedLoad);
	} else {
		await engine.executeRustCommand(command);
	}
	if (command.type === 'load' && command.key_shift !== undefined && command.key_shift !== 0) {
		const semitones = command.key_shift > 0 ? 1 : -1;
		for (let i = 0; i < Math.abs(command.key_shift); i += 1) {
			await engine.executeRustCommand({ type: 'key_nudge', deck: command.deck, semitones });
		}
	}
	return true;
}
