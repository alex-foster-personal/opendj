/**
 * The launch screen's one state machine (OPS-10 / OPS-33 amended Mon 16 Nov 2026).
 *
 * The overlay, the skip key, the agent `launch_skip` command and the UI mirror
 * all read and drive this module, so what an agent sees is what is on screen.
 * The rules live in launch-progress.ts (pure, tested with a fake clock); this
 * file holds the live state and sets ONE timer at a time (next beat end or
 * escape deadline), never a frame loop. The animation itself is CSS.
 */
import {
	bootGlassLevel,
	initialMilestones,
	launchLiftReason,
	launchNextCheckMs,
	launchScreenLevel,
	launchSkipAllowed,
	launchWaitingFor,
	MILESTONE_LABELS,
	pendingMilestones,
	type LaunchLiftInput,
	type LaunchLiftReason,
	type LaunchMilestoneId,
	type LaunchMilestones,
	type MilestoneState
} from './launch-progress';
import {
	LAUNCH_LIFT_FADE_MS,
	LAUNCH_LIFT_FILL_MS,
	LAUNCH_VARIANTS,
	launchBeatAt,
	launchBeatsMs,
	type LaunchBeat,
	type LaunchVariantId
} from './launch-timing';

/** `off`: this page load never showed it (a plain browser tab without ?launch=1). */
export type LaunchPhase = LaunchBeat | 'lifting' | 'lifted' | 'off';

/** How long the small glass shows full before it fades. */
export const BOOT_GLASS_FULL_HOLD_MS = 1_000;

export interface LaunchClock {
	now(): number;
	setTimeout(fn: () => void, ms: number): unknown;
	clearTimeout(handle: unknown): void;
}

const realClock: LaunchClock = {
	now: () => performance.now(),
	setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
	clearTimeout: (handle) => globalThis.clearTimeout(handle as ReturnType<typeof setTimeout>)
};

export const launch = $state({
	enabled: false,
	/** why it is on or off, for agents */
	enabledBy: 'not_started' as string,
	variant: 'medium' as LaunchVariantId,
	reducedMotion: false,
	mountedAt: 0,
	engineAnsweredAt: null as number | null,
	milestones: initialMilestones() as LaunchMilestones,
	skipRequested: false,
	lifting: false,
	lifted: false,
	liftReason: null as LaunchLiftReason | null,
	/** small glass: true from the lift until it has shown full and faded */
	glassVisible: false,
	/** bumped by each timer so $derived readers of elapsed time re-read */
	tick: 0
});

let clock: LaunchClock = realClock;
let checkTimer: unknown = null;
let glassTimer: unknown = null;
const liftListeners = new Set<() => void>();
/** Other boot surfaces (the start menu) that must also be gone before heavy first-use work. */
let extraSurfaceOpen: () => boolean = () => false;
/**
 * RESCUE-17257: the mode gate. Session and rescue restore load decks (and a
 * crash rescue plays them), so they wait until a performance mode is chosen
 * from the start menu, never behind it. A page load with no launch screen (a
 * browser tab, a second window) has no menu, so its gate is open from the start.
 */
let modeGateOpen = false;
let modeGateWaiters: Array<() => void> = [];

/** Test seam: a fake clock; null restores the real one. */
export function setLaunchClockForTests(fake: LaunchClock | null): void {
	clock = fake ?? realClock;
}

export interface StartLaunchOptions {
	enabled: boolean;
	enabledBy: string;
	variant: LaunchVariantId;
	reducedMotion: boolean;
}

/** Called once by the root layout as it mounts. */
export function startLaunch(options: StartLaunchOptions): void {
	launch.enabled = options.enabled;
	launch.enabledBy = options.enabledBy;
	launch.variant = options.variant;
	launch.reducedMotion = options.reducedMotion;
	launch.mountedAt = clock.now();
	launch.lifted = !options.enabled;
	launch.glassVisible = options.enabled;
	if (!options.enabled) openLaunchModeGate();
	_evaluate();
}

/** Open the mode gate: a mode was chosen (menu, its skip pref, or no menu at all). Idempotent. */
export function openLaunchModeGate(): void {
	if (modeGateOpen) return;
	modeGateOpen = true;
	const waiters = modeGateWaiters;
	modeGateWaiters = [];
	for (const resolve of waiters) resolve();
}

/** True once restore may load decks: a mode has been chosen, or this load has no start menu. */
export function launchModeChosen(): boolean {
	return modeGateOpen;
}

/** Resolves once a mode is chosen (at once when it already has). */
export function whenLaunchModeChosen(): Promise<void> {
	if (modeGateOpen) return Promise.resolve();
	return new Promise((resolve) => modeGateWaiters.push(resolve));
}

function _elapsed(): number {
	return clock.now() - launch.mountedAt;
}

function _liftInput(): LaunchLiftInput {
	return {
		elapsedMs: _elapsed(),
		beatsMs: launchBeatsMs(LAUNCH_VARIANTS[launch.variant], launch.reducedMotion),
		milestones: launch.milestones,
		engineAnsweredAtMs:
			launch.engineAnsweredAt === null ? null : launch.engineAnsweredAt - launch.mountedAt,
		skipRequested: launch.skipRequested
	};
}

function _evaluate(): void {
	if (checkTimer !== null) clock.clearTimeout(checkTimer);
	checkTimer = null;
	launch.tick += 1;
	_evaluateGlass();
	if (!launch.enabled || launch.lifting || launch.lifted) return;
	const input = _liftInput();
	const reason = launchLiftReason(input);
	if (reason !== null) {
		_lift(reason);
		return;
	}
	const next = launchNextCheckMs(input);
	if (next !== null) checkTimer = clock.setTimeout(_evaluate, Math.max(0, next - input.elapsedMs));
}

function _lift(reason: LaunchLiftReason): void {
	launch.liftReason = reason;
	launch.lifting = true;
	// A skip lifts at once; a ready lift lets the glass ease to its level first.
	const ms = reason === 'skipped' ? 0 : LAUNCH_LIFT_FILL_MS + LAUNCH_LIFT_FADE_MS;
	const done = (): void => {
		launch.lifting = false;
		launch.lifted = true;
		launch.tick += 1;
		for (const listener of liftListeners) listener();
		_evaluateGlass();
	};
	if (ms === 0) done();
	else if (ms > 0) clock.setTimeout(done, ms);
}

function _evaluateGlass(): void {
	if (!launch.enabled || !launch.lifted || !launch.glassVisible) return;
	if (pendingMilestones(launch.milestones).length > 0 || extraSurfaceOpen()) {
		if (glassTimer !== null) clock.clearTimeout(glassTimer);
		glassTimer = null;
		return;
	}
	if (glassTimer !== null) return;
	glassTimer = clock.setTimeout(() => {
		glassTimer = null;
		if (pendingMilestones(launch.milestones).length === 0 && !extraSurfaceOpen()) {
			launch.glassVisible = false;
		}
	}, BOOT_GLASS_FULL_HOLD_MS);
}

/** Record a boot milestone. Idempotent; `done` never goes back to pending. */
export function noteLaunchMilestone(id: LaunchMilestoneId, state: MilestoneState = 'done'): void {
	const current = launch.milestones[id];
	if (current === state || current === 'done') return;
	launch.milestones = { ...launch.milestones, [id]: state };
	if (id === 'engine_health' && state === 'done' && launch.engineAnsweredAt === null) {
		launch.engineAnsweredAt = clock.now();
	}
	_evaluate();
}

export type LaunchSkipOutcome =
	{ applied: true } | { applied: false; reason: 'not_showing' | 'engine_not_answered' };

/** The one skip path: the overlay's click and keys and the agent command all call it. */
export function requestLaunchSkip(): LaunchSkipOutcome {
	if (!launch.enabled || launch.lifted || launch.lifting)
		return { applied: false, reason: 'not_showing' };
	if (!launchSkipAllowed(launch.milestones))
		return { applied: false, reason: 'engine_not_answered' };
	launch.skipRequested = true;
	_evaluate();
	return { applied: true };
}

/** Run `fn` once the launch screen has lifted (at once when it already has). */
export function onLaunchLifted(fn: () => void): () => void {
	if (launch.lifted) {
		fn();
		return () => {};
	}
	liftListeners.add(fn);
	return () => liftListeners.delete(fn);
}

/** Phase 2 hook: the start menu registers itself so the boot window stays protected while it is up. */
export function registerBootSurface(isOpen: () => boolean): void {
	extraSurfaceOpen = isOpen;
}

/** Re-check the small glass after another boot surface opened or closed. */
export function bootSurfaceChanged(): void {
	_evaluate();
}

/** True once nothing of the boot sequence covers the app: heavy first-use work (the sampler) may start. */
export function bootSurfacesClear(): boolean {
	return launch.lifted && !extraSurfaceOpen();
}

/** The beat (or lift state) on screen now. */
export function launchPhase(): LaunchPhase {
	void launch.tick;
	if (!launch.enabled) return 'off';
	if (launch.lifted) return 'lifted';
	if (launch.lifting) return 'lifting';
	return launchBeatAt(_elapsed(), LAUNCH_VARIANTS[launch.variant], launch.reducedMotion);
}

export function launchLevel(): number {
	return launchScreenLevel(launch.milestones);
}

export function bootGlassPendingLabels(): string[] {
	return pendingMilestones(launch.milestones).map((id) => MILESTONE_LABELS[id]);
}

/** UI mirror `launch` section: agents read the launch screen from here. */
export function launchMirrorSnapshot(): Record<string, unknown> {
	return {
		enabled: launch.enabled,
		enabled_by: launch.enabledBy,
		phase: launchPhase(),
		variant: launch.variant,
		reduced_motion: launch.reducedMotion,
		level: Math.round(launchLevel() * 1000) / 1000,
		milestones: { ...launch.milestones },
		skip_allowed: launch.enabled && !launch.lifted && launchSkipAllowed(launch.milestones),
		waiting_for: launch.lifted ? null : launchWaitingFor(launch.milestones),
		lift_reason: launch.liftReason,
		mode_chosen: modeGateOpen
	};
}

/** UI mirror `loading_glass` section: the small glass after the lift. */
export function loadingGlassMirrorSnapshot(): Record<string, unknown> {
	return {
		visible: launch.enabled && launch.lifted && launch.glassVisible,
		level: Math.round(bootGlassLevel(launch.milestones) * 1000) / 1000,
		pending: bootGlassPendingLabels()
	};
}

/** Test-only: back to a fresh page load. */
export function resetLaunchForTests(): void {
	if (checkTimer !== null) clock.clearTimeout(checkTimer);
	if (glassTimer !== null) clock.clearTimeout(glassTimer);
	checkTimer = null;
	glassTimer = null;
	liftListeners.clear();
	extraSurfaceOpen = () => false;
	modeGateOpen = false;
	modeGateWaiters = [];
	launch.enabled = false;
	launch.enabledBy = 'not_started';
	launch.variant = 'medium';
	launch.reducedMotion = false;
	launch.mountedAt = 0;
	launch.engineAnsweredAt = null;
	launch.milestones = initialMilestones();
	launch.skipRequested = false;
	launch.lifting = false;
	launch.lifted = false;
	launch.liftReason = null;
	launch.glassVisible = false;
	launch.tick = 0;
}
