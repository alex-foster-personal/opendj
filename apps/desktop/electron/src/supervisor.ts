// Post-boot engine supervision: reap, restart, fatal UI, shell health.
//
// Port of apps/desktop/src-tauri/src/supervisor.rs (INSTALL-23). The state
// machine, poll interval, recovery timeout, log lines and window titles are
// the same. The window and dialogs are reached through `SupervisorSurface`, so
// the machine is testable without an Electron runtime.

import * as fs from 'node:fs';
import * as path from 'node:path';

import { ENGINE_LOG_MIN_FREE_BYTES, diskFreeBytes } from './engine-log';
import {
	BOOT_TIMEOUT_MS,
	type Engine,
	type EngineHealthProbeResult,
	type ExitInfo,
	engineHealthProbe,
	enginePort,
	spawnEngine
} from './engine';
import {
	type LaunchPlan,
	type LockProbe,
	inspectLock,
	lockPath,
	originForAdopt,
	pidCanAct,
	readLockFields,
	stopHolderPid
} from './launch';
import type { ShellHealthServer } from './shell-health';
import { appendShellLog, utcTimestampIso } from './shell-log';
import { recordCrash } from './crash-log';
import { RESTART_BACKOFF, RestartBackoff, type RestartBackoffPolicy } from './restart-backoff';

export const POLL_INTERVAL_MS = 5_000;
/** Consecutive failed health probes before a live engine counts as dead. Matches the Tauri shell. */
export const UNRESPONSIVE_AFTER_MISSES = 6;
export const PARENT_FILE = '.engine.parent';
export const PARENT_PREV_FILE = '.engine.parent.prev';

export type SupervisorPhase =
	| 'running'
	| 'dead'
	| 'reaping'
	| 'restarting'
	| 'awaiting-disk-space'
	| 'fatal'
	| 'awaiting-relaunch';

/** Whether a shell-health relaunch should start a fresh engine in this phase. */
export function relaunchApplies(phase: SupervisorPhase): boolean {
	switch (phase) {
		case 'running':
		case 'reaping':
			return false;
		case 'dead':
		case 'restarting':
		case 'awaiting-disk-space':
		case 'fatal':
		case 'awaiting-relaunch':
			return true;
		default: {
			const _exhaustive: never = phase;
			throw new Error(`Unhandled supervisor phase: ${_exhaustive}`);
		}
	}
}

export type Supervised =
	| { kind: 'spawned'; engine: Engine }
	| { kind: 'adopted'; pid: number; host: string; port: number };

export function supervisedOrigin(s: Supervised): string {
	return s.kind === 'spawned' ? s.engine.origin() : originForAdopt(s.host, s.port);
}

export function supervisedPort(s: Supervised): number {
	return s.kind === 'spawned' ? s.engine.port : s.port;
}

export function supervisedPid(s: Supervised): number {
	return s.kind === 'spawned' ? s.engine.pid : s.pid;
}

export function readParentFilePid(dataDir: string): number | null {
	const file = path.join(dataDir, PARENT_FILE);
	try {
		const raw = fs.readFileSync(file, 'utf8').trim();
		const pid = Number.parseInt(raw, 10);
		return Number.isFinite(pid) && pid > 0 ? pid : null;
	} catch {
		return null;
	}
}

function readParentPrevPid(dataDir: string): number | null {
	const file = path.join(dataDir, PARENT_PREV_FILE);
	try {
		const raw = fs.readFileSync(file, 'utf8').trim();
		const pid = Number.parseInt(raw, 10);
		return Number.isFinite(pid) && pid > 0 ? pid : null;
	} catch {
		return null;
	}
}

function writeParentPrevPid(dataDir: string, pid: number): void {
	const file = path.join(dataDir, PARENT_PREV_FILE);
	fs.writeFileSync(file, `${pid}\n`, { mode: 0o600 });
	fs.chmodSync(file, 0o600);
}

function clearParentPrevPid(dataDir: string): void {
	try {
		fs.unlinkSync(path.join(dataDir, PARENT_PREV_FILE));
	} catch {
		// absent is fine
	}
}

/** Relinquish our PID in `.engine.parent`, restoring a live earlier adopter when one exists. */
export function releaseParentWatchOwnership(dataDir: string, shellPid = process.pid): void {
	const recorded = readParentFilePid(dataDir);
	if (recorded !== shellPid) return;
	const parentPath = path.join(dataDir, PARENT_FILE);
	const fallback = readParentPrevPid(dataDir);
	try {
		if (fallback !== null && pidCanAct(fallback)) {
			fs.writeFileSync(parentPath, `${fallback}\n`, { mode: 0o600 });
			fs.chmodSync(parentPath, 0o600);
			clearParentPrevPid(dataDir);
			appendShellLog('INFO', `restored ${PARENT_FILE} to live adopter pid ${fallback} on adopt quit`);
			return;
		}
		clearParentPrevPid(dataDir);
		fs.unlinkSync(parentPath);
		appendShellLog(
			'INFO',
			'cleared .engine.parent on adopt quit so parent_watch falls back to OPENDJ_PARENT_PID'
		);
	} catch (error) {
		appendShellLog('WARN', `could not update ${PARENT_FILE} on adopt quit: ${String(error)}`);
	}
}

export async function shutdownSupervised(s: Supervised, dataDir?: string): Promise<void> {
	if (s.kind === 'spawned') {
		await s.engine.shutdown();
		return;
	}
	// An adopted engine belongs to another shell; quitting this one must not stop it.
	if (dataDir !== undefined) releaseParentWatchOwnership(dataDir);
}

/** Drop a supervised engine so restart can inspect the lock. Not used on shell quit. */
export async function releaseSupervisedForRestart(s: Supervised): Promise<void> {
	if (s.kind === 'spawned') await s.engine.shutdown();
	else await stopHolderPid(s.pid);
}

export interface SupervisorPaths {
	payload: string;
	dataDir: string;
	logPath: string;
	productName: string;
}

/** What the page is told about the engine (bridge `opendjShell.engine`, ENGINE-SUPERVISE-BACKOFF). */
export interface EngineShellState {
	phase: 'running' | 'restarting' | 'waiting-disk';
	/** Restart attempts since the engine last ran stably; 0 while it runs stably. */
	attempt: number;
	/** Epoch ms of the next restart attempt; null when none is scheduled. */
	nextRetryAt: number | null;
	reason: string | null;
	failedAttempts: number;
}

/** Everything the machine does to the outside world. */
export interface SupervisorSurface {
	setTitle(title: string): void;
	navigateToOrigin(origin: string): void;
	navigateFatal(info: { exitCode: number; pid: number; port: number; healthPort: number }): void;
	/** Native Relaunch/Quit dialog. Resolves with the user's choice; `signal` closes it when the engine recovers. */
	showFatalDialog(detail: string, signal: AbortSignal): Promise<'relaunch' | 'quit' | 'dismissed'>;
	/** Push the engine state to the page so it can show "backend restarting" and hold writes. */
	engineState(state: EngineShellState): void;
	quit(code: number): void;
}

/** Seams for tests; production uses the real engine, lock and disk. */
export interface SupervisorDeps {
	health: (port: number) => Promise<EngineHealthProbeResult>;
	lockProbe: (lock: string) => LockProbe | null;
	spawn: (payload: string, dataDir: string, logPath: string, port: number) => Engine;
	freePort: () => Promise<number>;
	diskFree: (dir: string) => number;
	pidCanAct: (pid: number) => boolean;
	bootTimeoutMs: number;
	backoff: RestartBackoffPolicy;
}

export function defaultDeps(lockProbe: (lock: string) => LockProbe | null): SupervisorDeps {
	return {
		health: (port) => engineHealthProbe(port),
		lockProbe,
		spawn: spawnEngine,
		freePort: enginePort,
		diskFree: diskFreeBytes,
		pidCanAct,
		bootTimeoutMs: BOOT_TIMEOUT_MS,
		backoff: RESTART_BACKOFF
	};
}

export interface DeathInfo {
	exitCode: number | null;
	/** Only known when this shell is the real parent (spawned). */
	signal: string | null;
	lockPid: number | null;
	lockPort: number | null;
	/** The pid was still alive: the engine stopped answering health, it did not exit. Never logged as an exit code. */
	unresponsive: boolean;
}

/**
 * `engine-exited(signal N)` / `engine-exited(code N)`; a signal wins over a stray code.
 * `engine-unresponsive(...)` when the process was still alive, as in the Tauri shell.
 */
export function exitReason(death: Pick<DeathInfo, 'exitCode' | 'signal' | 'unresponsive'>): string {
	if (death.unresponsive) return `engine-unresponsive(pid alive, ${UNRESPONSIVE_AFTER_MISSES} health checks missed)`;
	if (death.signal !== null) return `engine-exited(signal ${death.signal})`;
	if (death.exitCode !== null) return `engine-exited(code ${death.exitCode})`;
	return 'engine-exited(unknown)';
}

/** CRASH-16283: the crash list record of an engine death. `detail` carries the signal line the next engine copies
 * into the error sink, so a native fault (SIGBUS) is never told apart from a kill only by a log file. */
export function engineDeathRecord(death: Pick<DeathInfo, 'exitCode' | 'signal' | 'unresponsive'>): {
	kind: 'engine-hang' | 'engine-exit';
	reason: string;
	detail: string;
} {
	return {
		kind: death.unresponsive ? 'engine-hang' : 'engine-exit',
		reason: deathReason(death.unresponsive, death.exitCode),
		detail: exitReason(death)
	};
}

/** What happened to the engine, for the restart log. Mirrors the Tauri shell's `death_reason`. */
export function deathReason(unresponsive: boolean, exitCode: number | null): string {
	return unresponsive ? 'it stopped answering health checks' : `exit code ${exitCode ?? -1}`;
}

/** The native dialog raised after repeated failed restarts. Retries carry on behind it. */
export function fatalDialogDetail(
	unresponsive: boolean,
	exitCode: number | null,
	pid: number | null,
	port: number | null,
	failedAttempts = 0,
	maxDelayMs = RESTART_BACKOFF.maxMs
): string {
	const what = unresponsive ? 'The engine stopped answering' : `The engine exited with code ${exitCode ?? -1}`;
	const tried =
		failedAttempts > 0
			? `\n\n${failedAttempts} restarts in a row failed. Open DJ keeps retrying every ${Math.round(maxDelayMs / 1000)} s.`
			: '';
	return `${what} (pid ${pid ?? 0}, port ${port ?? 0}).${tried}\n\nRelaunch tries again now, or quit the app.`;
}

export function writeParentFile(dataDir: string): void {
	const predecessor = readParentFilePid(dataDir);
	const file = path.join(dataDir, PARENT_FILE);
	fs.writeFileSync(file, `${process.pid}\n`, { mode: 0o600 });
	fs.chmodSync(file, 0o600);
	if (predecessor !== null && predecessor !== process.pid && pidCanAct(predecessor)) {
		writeParentPrevPid(dataDir, predecessor);
	}
}

class RestartParentWatchClaim {
	private held = true;

	constructor(private readonly dataDir: string) {}

	static write(dataDir: string): RestartParentWatchClaim {
		writeParentFile(dataDir);
		return new RestartParentWatchClaim(dataDir);
	}

	keep(): void {
		this.held = false;
	}

	release(): void {
		if (!this.held) return;
		releaseParentWatchOwnership(this.dataDir);
		this.held = false;
	}
}

export class EngineSupervisor {
	phase: SupervisorPhase = 'running';
	private supervised: Supervised | null;
	private exitCode: number | null = null;
	private exitSignal: string | null = null;
	private unresponsive = false;
	private lockPid: number | null = null;
	private lockPort: number | null = null;
	private missedProbes = 0;
	private readonly backoff: RestartBackoff;
	private lastEngineState = '';
	/** Closes the native dialog once the engine is back. */
	private dialogAbort: AbortController | null = null;
	private engineVersion: string | null = null;
	private stopped = false;
	private busy: Promise<void> = Promise.resolve();
	/** Cancels the health wait of a restart in flight, so quit does not wait out the boot timeout. */
	private restartAbort: AbortController | null = null;

	constructor(
		supervised: Supervised,
		readonly paths: SupervisorPaths,
		readonly shellHealth: ShellHealthServer,
		private readonly surface: SupervisorSurface,
		private readonly deps: SupervisorDeps,
		private readonly now: () => number = Date.now
	) {
		this.supervised = supervised;
		this.backoff = new RestartBackoff(deps.backoff);
	}

	current(): Supervised | null {
		return this.supervised;
	}

	/** Run the poll loop until `shutdown`. */
	start(pollMs = POLL_INTERVAL_MS): void {
		const loop = async (): Promise<void> => {
			while (!this.stopped) {
				await this.serialized(() => this.tick());
				if (this.shellHealth.takeRelaunchRequest()) {
					const phase = this.phase;
					if (relaunchApplies(phase)) {
						appendShellLog('INFO', `relaunch requested over shell health (phase ${phase})`);
						await this.requestRelaunch();
					} else {
						appendShellLog('INFO', `relaunch request ignored: engine is ${phase}`);
					}
				}
				await new Promise((resolve) => setTimeout(resolve, pollMs));
			}
		};
		void loop();
	}

	/** Ticks and relaunches never overlap: each waits for the previous one. */
	private serialized(work: () => Promise<void>): Promise<void> {
		const next = this.busy.then(work, work);
		this.busy = next.catch((error: unknown) => appendShellLog('ERROR', `supervisor step failed: ${String(error)}`));
		return this.busy;
	}

	async shutdown(): Promise<void> {
		this.stopped = true;
		this.restartAbort?.abort();
		this.dialogAbort?.abort();
		await this.busy;
		const running = this.supervised;
		this.supervised = null;
		if (running !== null) await shutdownSupervised(running, this.paths.dataDir);
	}

	requestRelaunch(): Promise<void> {
		appendShellLog('INFO', 'user chose relaunch');
		return this.serialized(async () => {
			await this.attemptRestart();
		});
	}

	async tick(): Promise<void> {
		switch (this.phase) {
			case 'running': {
				const dead = await this.detectDeath();
				if (dead === null) {
					this.backoff.noteHealthy(this.now());
					this.publishRunning();
					return;
				}
				this.phase = 'dead';
				this.engineVersion = null;
				this.exitCode = dead.exitCode;
				this.exitSignal = dead.signal;
				this.unresponsive = dead.unresponsive;
				this.lockPid = dead.lockPid;
				this.lockPort = dead.lockPort;
				appendShellLog('WARN', `${exitReason(dead)} pid=${dead.lockPid ?? 0} port=${dead.lockPort ?? 0}`);
				this.updateSurfaces();
				await this.reapChild();
				this.phase = 'restarting';
				const scheduledAt = this.now();
				this.backoff.scheduleAfterDeath(scheduledAt);
				appendShellLog(
					'INFO',
					`engine restart ${this.backoff.attempts + 1} scheduled in ${(this.backoff.nextAttemptAt ?? scheduledAt) - scheduledAt} ms`
				);
				this.updateSurfaces();
				return;
			}
			case 'restarting': {
				if (!this.backoff.due(this.now())) {
					this.publishRestarting();
					return;
				}
				if (await this.attemptRestart()) return;
				if (this.stopped) return;
				if (this.isLowDisk()) {
					this.enterAwaitingDisk();
					return;
				}
				if (this.backoff.shouldTellUser()) void this.showFatalDialog();
				return;
			}
			case 'awaiting-disk-space': {
				if (this.diskRecovered()) {
					if (await this.attemptRestart()) {
						appendShellLog('INFO', 'engine restarted after low disk recovered');
						return;
					}
					this.phase = 'awaiting-disk-space';
				}
				this.publishAwaitingDisk();
				return;
			}
			case 'fatal':
			case 'awaiting-relaunch':
			case 'dead':
				this.publishDead();
				return;
			case 'reaping':
				return;
		}
	}

	private async detectDeath(): Promise<DeathInfo | null> {
		const holder = readLockFields(lockPath(this.paths.dataDir));
		const running = this.supervised;
		if (running === null) return null;
		if (running.kind === 'spawned') {
			const engine = running.engine;
			const exit: ExitInfo | null = engine.tryReap();
			const lockPid = holder?.pid ?? engine.pid;
			const lockPort = holder?.port ?? engine.port;
			if (exit !== null) return { exitCode: exit.code, signal: exit.signal, lockPid, lockPort, unresponsive: false };
			if (engine.isLogFailed()) return { exitCode: 1, signal: null, lockPid, lockPort, unresponsive: false };
			const spawnedHealth = await this.deps.health(engine.port);
			if (!spawnedHealth.ok) {
				if (!this.deps.pidCanAct(engine.pid)) {
					return { exitCode: 1, signal: null, lockPid: engine.pid, lockPort: engine.port, unresponsive: false };
				}
				return this.missedHealth(lockPid, engine.port);
			}
			this.engineVersion = spawnedHealth.version;
			this.missedProbes = 0;
			return null;
		}
		if (!this.deps.pidCanAct(running.pid)) {
			return { exitCode: 1, signal: null, lockPid: running.pid, lockPort: running.port, unresponsive: false };
		}
		const adoptedHealth = await this.deps.health(running.port);
		if (!adoptedHealth.ok) {
			return this.missedHealth(running.pid, running.port);
		}
		this.engineVersion = adoptedHealth.version;
		this.missedProbes = 0;
		return null;
	}

	/**
	 * A live pid that stops answering is dead only after several misses in a row, as in the Tauri shell.
	 * It has no exit code: it is reported as unresponsive, never as an exit it never had.
	 */
	private missedHealth(lockPid: number, lockPort: number): DeathInfo | null {
		this.missedProbes += 1;
		if (this.missedProbes < UNRESPONSIVE_AFTER_MISSES) {
			appendShellLog(
				'WARN',
				`engine health check missed (${this.missedProbes}/${UNRESPONSIVE_AFTER_MISSES}) pid=${lockPid} port=${lockPort}; pid alive, not restarting yet`
			);
			return null;
		}
		return { exitCode: null, signal: null, lockPid, lockPort, unresponsive: true };
	}

	private async reapChild(): Promise<void> {
		this.phase = 'reaping';
		const running = this.supervised;
		if (running?.kind === 'spawned' && running.engine.tryReap() === null) {
			// Detected by health, not by exit: make sure it is really gone.
			await running.engine.shutdown();
		}
		appendShellLog('INFO', 'engine child reaped');
	}

	private async attemptRestart(): Promise<boolean> {
		if (this.stopped) return false;
		this.phase = 'restarting';
		this.backoff.recordAttempt();
		appendShellLog('INFO', `engine restart attempt ${this.backoff.attempts} (failed in a row: ${this.backoff.failures})`);
		this.updateSurfaces();
		const reason = deathReason(this.unresponsive, this.exitCode);
		recordCrash(engineDeathRecord({ exitCode: this.exitCode, signal: this.exitSignal, unresponsive: this.unresponsive }));
		const { payload, dataDir, logPath } = this.paths;
		if (this.stopped) return false;
		const old = this.supervised;
		this.supervised = null;
		if (old !== null) await releaseSupervisedForRestart(old);
		// Quit can begin while stopping the old holder; do not respawn into it.
		if (this.stopped) {
			appendShellLog('INFO', 'quit began during restart; not respawning');
			return false;
		}
		let parentWatchClaim: RestartParentWatchClaim;
		try {
			parentWatchClaim = RestartParentWatchClaim.write(dataDir);
		} catch (error) {
			return this.restartFailed(`restart failed: ${(error as Error).message}`);
		}
		const plan: LaunchPlan = await inspectLock(
			lockPath(dataDir),
			(port) => this.deps.health(port).then((result) => result.ok),
			this.deps.lockProbe
		);
		if (plan.kind === 'adopt') {
			if (this.stopped) {
				appendShellLog('INFO', 'quit began during restart; not adopting');
				parentWatchClaim.release();
				return false;
			}
			parentWatchClaim.keep();
			this.supervised = { kind: 'adopted', pid: plan.pid, host: plan.host, port: plan.port };
			return this.restarted(reason);
		}
		if (plan.kind === 'stop-or-quit') {
			parentWatchClaim.release();
			return this.restartFailed(`engine fatal: lock held by pid ${plan.pid}: ${plan.detail}`);
		}
		let engine: Engine;
		try {
			const port = await this.deps.freePort();
			if (this.stopped) {
				appendShellLog('INFO', 'quit began during restart; not spawning the new engine');
				parentWatchClaim.release();
				return false;
			}
			engine = this.deps.spawn(payload, dataDir, logPath, port);
		} catch (error) {
			parentWatchClaim.release();
			return this.restartFailed(`restart failed: ${(error as Error).message}`);
		}
		if (this.stopped) {
			appendShellLog('INFO', 'quit began during restart; stopping the new engine');
			await engine.shutdown();
			parentWatchClaim.release();
			return false;
		}
		// No await between the stopped check above and this assignment, so shutdown() cannot slip in between.
		const abort = new AbortController();
		this.restartAbort = abort;
		try {
			await engine.waitUntilHealthy(this.deps.bootTimeoutMs, abort.signal);
		} catch (error) {
			await engine.shutdown();
			parentWatchClaim.release();
			// Quit cancelled the wait; it is not a restart failure.
			if (this.stopped) return false;
			return this.restartFailed(`restart failed: ${(error as Error).message}`);
		} finally {
			this.restartAbort = null;
		}
		parentWatchClaim.keep();
		this.supervised = { kind: 'spawned', engine };
		return this.restarted(reason);
	}

	private restarted(reason: string): boolean {
		this.phase = 'running';
		this.missedProbes = 0;
		this.backoff.recordSuccess(this.now());
		this.dialogAbort?.abort();
		appendShellLog('INFO', `${utcTimestampIso()} engine restarted after ${reason}`);
		this.updateSurfaces();
		const running = this.supervised;
		if (running !== null) this.surface.navigateToOrigin(supervisedOrigin(running));
		this.surface.setTitle(this.paths.productName);
		return true;
	}

	/** A failed attempt never ends supervision: the next one is scheduled with backoff. */
	private restartFailed(line: string): boolean {
		appendShellLog('ERROR', line);
		const failedAt = this.now();
		this.backoff.recordFailure(failedAt);
		this.phase = 'restarting';
		appendShellLog(
			'WARN',
			`engine restart failed ${this.backoff.failures} time(s) in a row; next attempt in ${(this.backoff.nextAttemptAt ?? failedAt) - failedAt} ms`
		);
		this.updateSurfaces();
		return false;
	}

	private isLowDisk(): boolean {
		try {
			return this.deps.diskFree(this.paths.dataDir) < ENGINE_LOG_MIN_FREE_BYTES;
		} catch {
			return false;
		}
	}

	private diskRecovered(): boolean {
		try {
			return this.deps.diskFree(this.paths.dataDir) >= ENGINE_LOG_MIN_FREE_BYTES;
		} catch {
			return false;
		}
	}

	private enterAwaitingDisk(): void {
		this.phase = 'awaiting-disk-space';
		appendShellLog('WARN', 'engine awaiting disk space recovery');
		this.updateSurfaces();
	}

	private publishAwaitingDisk(): void {
		this.shellHealth.update({
			status: 'waiting',
			engine: 'waiting-disk',
			lock_pid: this.lockPid,
			lock_port: this.lockPort,
			exit_code: this.exitCode,
			reason: 'low-disk',
			engine_version: null
		});
		this.surface.setTitle(`${this.paths.productName} - waiting for disk space`);
		this.pushEngineState('waiting-disk');
	}

	private publishRunning(): void {
		const running = this.supervised;
		const fields =
			readLockFields(lockPath(this.paths.dataDir)) ??
			(running === null ? null : { pid: supervisedPid(running), port: supervisedPort(running) });
		this.shellHealth.update({
			status: 'ok',
			engine: 'running',
			lock_pid: fields?.pid ?? 0,
			lock_port: fields?.port ?? 0,
			exit_code: null,
			reason: null,
			engine_version: this.engineVersion
		});
		this.surface.setTitle(this.paths.productName);
		this.pushEngineState('running');
	}

	private publishRestarting(): void {
		this.shellHealth.update({
			status: 'restarting',
			engine: 'restarting',
			lock_pid: this.lockPid,
			lock_port: this.lockPort,
			exit_code: this.exitCode,
			reason: null,
			engine_version: null
		});
		this.surface.setTitle(this.restartingTitle());
		this.pushEngineState('restarting');
	}

	private restartingTitle(): string {
		const next = this.backoff.nextAttemptAt;
		if (next === null) return `${this.paths.productName} - engine restarting`;
		const seconds = Math.max(0, Math.ceil((next - this.now()) / 1000));
		return `${this.paths.productName} - engine restarting (attempt ${this.backoff.attempts + 1} in ${seconds} s)`;
	}

	/** Tell the page, only when something changed. */
	private pushEngineState(phase: EngineShellState['phase']): void {
		const state: EngineShellState = {
			phase,
			attempt: phase === 'running' ? 0 : this.backoff.attempts,
			nextRetryAt: phase === 'restarting' ? this.backoff.nextAttemptAt : null,
			reason: phase === 'running' ? null : deathReason(this.unresponsive, this.exitCode),
			failedAttempts: this.backoff.failures
		};
		const key = JSON.stringify(state);
		if (key === this.lastEngineState) return;
		this.lastEngineState = key;
		this.surface.engineState(state);
	}

	private publishDead(): void {
		this.shellHealth.update({
			status: 'dead',
			engine: 'dead',
			lock_pid: this.lockPid,
			lock_port: this.lockPort,
			exit_code: this.exitCode,
			reason: null,
			engine_version: null
		});
		this.surface.setTitle(`${this.paths.productName} - engine dead`);
	}

	private updateSurfaces(): void {
		switch (this.phase) {
			case 'running':
				this.publishRunning();
				return;
			case 'restarting':
				this.publishRestarting();
				return;
			case 'awaiting-disk-space':
				this.publishAwaitingDisk();
				return;
			case 'dead':
				// The page stays put: it shows "backend restarting" from engineState and holds writes.
				this.publishDead();
				this.pushEngineState('restarting');
				return;
			case 'fatal':
			case 'awaiting-relaunch':
				this.publishDead();
				this.surface.navigateFatal({
					exitCode: this.exitCode ?? -1,
					pid: this.lockPid ?? 0,
					port: this.lockPort ?? 0,
					healthPort: this.shellHealth.port
				});
				return;
			case 'reaping':
				return;
		}
	}

	private async showFatalDialog(): Promise<void> {
		const detail = fatalDialogDetail(
			this.unresponsive,
			this.exitCode,
			this.lockPid,
			this.lockPort,
			this.backoff.failures,
			this.backoff.policy.maxMs
		);
		appendShellLog('ERROR', `engine still down after ${this.backoff.failures} restart attempts; telling the user, retries continue`);
		const abort = new AbortController();
		this.dialogAbort = abort;
		const choice = await this.surface.showFatalDialog(detail, abort.signal);
		if (this.dialogAbort === abort) this.dialogAbort = null;
		switch (choice) {
			case 'dismissed':
				return;
			case 'relaunch':
				if (this.phase === 'running') {
					appendShellLog('INFO', 'user chose relaunch but the engine is already back; ignored');
					return;
				}
				appendShellLog('INFO', 'user chose relaunch from native dialog');
				this.backoff.expedite(this.now());
				return;
			case 'quit':
				appendShellLog('INFO', 'engine fatal: restart declined');
				this.surface.quit(1);
				return;
			default: {
				const _exhaustive: never = choice;
				throw new Error(`Unhandled dialog choice: ${_exhaustive}`);
			}
		}
	}
}
