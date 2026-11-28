// The INSTALL-23 state machine, driven with real engine processes and a
// recording surface in place of the window.
import * as assert from 'node:assert/strict';
import * as fs from 'node:fs';
import * as path from 'node:path';
import { test } from 'node:test';

import { ENGINE_LOG_MIN_FREE_BYTES } from '../src/engine-log';
import { engineHealthProbe, freeLoopbackPort, spawnEngine } from '../src/engine';
import { makeLockProbe } from '../src/launch';
import { ShellHealthServer } from '../src/shell-health';
import { installShellLogging } from '../src/shell-log';
import {
	EngineSupervisor,
	type EngineShellState,
	PARENT_FILE,
	type SupervisorDeps,
	type SupervisorPhase,
	type SupervisorSurface,
	defaultDeps,
	engineDeathRecord,
	exitReason,
	fatalDialogDetail,
	readParentFilePid,
	relaunchApplies,
	releaseParentWatchOwnership,
	shutdownSupervised,
	supervisedOrigin,
	writeParentFile
} from '../src/supervisor';
import { RESTART_BACKOFF } from '../src/restart-backoff';
import { REPO_ROOT, fakePayload, killEngine, KILLED, pidGone, PYTHON, resolveRepoPython, scratchDir, waitFor } from './helpers';

// Supervisor decisions go to the shell log, as in the Tauri shell.
const shellLog = path.join(scratchDir('supervisor-shell-log'), 'shell.log');
installShellLogging(shellLog);

// ----- exit naming (#2801) ----------------------------------------------------
test('a signal kill is named by its signal', () => {
	assert.equal(exitReason({ exitCode: null, signal: 'SIGKILL', unresponsive: false }), 'engine-exited(signal SIGKILL)');
});
test('an ordinary exit is named by its code', () => {
	assert.equal(exitReason({ exitCode: 1, signal: null, unresponsive: false }), 'engine-exited(code 1)');
});
test('a signal wins over a placeholder exit code', () => {
	assert.equal(exitReason({ exitCode: 1, signal: 'SIGKILL', unresponsive: false }), 'engine-exited(signal SIGKILL)');
});
test('neither signal nor code says so rather than guessing', () => {
	assert.equal(exitReason({ exitCode: null, signal: null, unresponsive: false }), 'engine-exited(unknown)');
});
// Parity row 13: a live engine that stopped answering is named as hung, as the Tauri shell does, never as an exit code.
test('an unresponsive engine is named as unresponsive, not as an exit', () => {
	const reason = exitReason({ exitCode: null, signal: null, unresponsive: true });
	assert.equal(reason, 'engine-unresponsive(pid alive, 6 health checks missed)');
	assert.doesNotMatch(reason, /exited/);
});
test('the fatal dialog says a hung engine stopped answering, not that it exited', () => {
	const detail = fatalDialogDetail(true, null, 42, 8123);
	assert.match(detail, /^The engine stopped answering \(pid 42, port 8123\)\./);
	assert.doesNotMatch(detail, /exited with code/);
	assert.match(fatalDialogDetail(false, 3, 42, 8123), /^The engine exited with code 3 \(pid 42, port 8123\)\./);
});

// ----- the machine ----------------------------------------------------------------
interface Recorded {
	titles: string[];
	origins: string[];
	fatal: { exitCode: number; pid: number; port: number; healthPort: number }[];
	dialogs: string[];
	quits: number[];
	states: EngineShellState[];
}

function recordingSurface(choice: 'relaunch' | 'quit' = 'quit'): { surface: SupervisorSurface; seen: Recorded } {
	const seen: Recorded = { titles: [], origins: [], fatal: [], dialogs: [], quits: [], states: [] };
	return {
		seen,
		surface: {
			setTitle: (title) => seen.titles.push(title),
			navigateToOrigin: (origin) => seen.origins.push(origin),
			navigateFatal: (info) => seen.fatal.push(info),
			showFatalDialog: async (detail) => {
				seen.dialogs.push(detail);
				return choice;
			},
			engineState: (state) => seen.states.push(state),
			quit: (code) => seen.quits.push(code)
		}
	};
}

async function running(mode = 'healthy', overrides: Partial<SupervisorDeps> = {}, choice: 'relaunch' | 'quit' = 'quit') {
	const dir = scratchDir(`supervisor-${mode}`);
	const payload = fakePayload(dir, mode);
	const dataDir = path.join(dir, 'data');
	const logPath = path.join(dataDir, 'logs/engine.log');
	const engine = spawnEngine(fakePayload(dir, 'healthy'), dataDir, logPath, await freeLoopbackPort());
	await engine.waitUntilHealthy(10_000);
	const health = await ShellHealthServer.start(dataDir, () => '{}');
	const { surface, seen } = recordingSurface(choice);
	// No backoff wait by default, so one tick is one restart attempt; backoff has its own tests below.
	const deps: SupervisorDeps = {
		...defaultDeps(makeLockProbe(PYTHON)),
		bootTimeoutMs: 5_000,
		backoff: { ...RESTART_BACKOFF, initialMs: 0 },
		...overrides
	};
	// The restart payload is `mode`; the first engine is always healthy.
	fs.rmSync(payload, { recursive: true });
	fakePayload(dir, mode);
	const supervisor = new EngineSupervisor(
		{ kind: 'spawned', engine },
		{ payload, dataDir, logPath, productName: 'Open DJ' },
		health,
		surface,
		deps
	);
	return { supervisor, engine, health, seen, logPath };
}

test('a healthy engine publishes running and the plain title', async () => {
	const { supervisor, engine, health, seen } = await running();
	try {
		await supervisor.tick();
		assert.equal(supervisor.phase, 'running');
		assert.equal(health.current().engine, 'running');
		assert.equal(health.current().lock_pid, engine.pid);
		assert.deepEqual(seen.titles, ['Open DJ']);
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('a killed engine is detected, reaped, and restarted on a fresh port', async () => {
	const { supervisor, engine, health, seen } = await running();
	try {
		killEngine(engine.pid);
		await engine.waitReap();
		await supervisor.tick();
		assert.equal(supervisor.phase, 'restarting');
		assert.equal(seen.fatal.length, 0, 'the page stays put while the engine restarts; no fatal page');
		assert.equal(seen.states.at(-1)?.phase, 'restarting', 'the page is told the backend is restarting');
		await supervisor.tick();
		assert.equal(supervisor.phase, 'running');
		const current = supervisor.current();
		assert.ok(current !== null && current.kind === 'spawned');
		assert.notEqual(current.engine.pid, engine.pid);
		assert.deepEqual(seen.origins, [supervisedOrigin(current)]);
		const log = fs.readFileSync(shellLog, 'utf8');
		assert.match(log, new RegExp(`engine-exited\\(${KILLED.exit}\\)`));
		assert.match(log, new RegExp(`\\d{4}-\\d\\d-\\d\\dT[\\d:.]+\\+00:00 engine restarted after exit code ${KILLED.code}`));
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('[ENGINE-SUPERVISE-BACKOFF] a restart that fails is retried with backoff, never left fatal', async () => {
	const { supervisor, engine, health, seen } = await running('exit', { backoff: { ...RESTART_BACKOFF, initialMs: 0 } });
	try {
		killEngine(engine.pid);
		await engine.waitReap();
		await supervisor.tick(); // dead -> restarting
		await supervisor.tick(); // restart attempt fails
		assert.equal(supervisor.phase, 'restarting', 'a failed attempt schedules the next one');
		assert.equal(health.current().engine, 'restarting');
		assert.equal(seen.fatal.length, 0);
		assert.match(seen.titles.at(-1) ?? '', /^Open DJ - engine restarting/);
		const state = seen.states.at(-1);
		assert.equal(state?.phase, 'restarting');
		assert.equal(state?.failedAttempts, 1);
		await supervisor.tick(); // second attempt also fails
		assert.equal(seen.states.at(-1)?.failedAttempts, 2);
		assert.equal(seen.dialogs.length, 0, 'no dialog before eight failures');
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('a failed restart on a full disk waits for space instead of going fatal', async () => {
	const { supervisor, engine, health, seen } = await running('exit', { diskFree: () => 0 });
	try {
		killEngine(engine.pid);
		await engine.waitReap();
		await supervisor.tick();
		await supervisor.tick();
		assert.equal(supervisor.phase, 'awaiting-disk-space');
		assert.equal(health.current().reason, 'low-disk');
		assert.equal(seen.titles.at(-1), 'Open DJ - waiting for disk space');
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('once disk space is back, the waiting engine is restarted', async () => {
	let free = 0;
	const { supervisor, engine, health } = await running('healthy', { diskFree: () => free });
	try {
		supervisor.phase = 'awaiting-disk-space';
		await supervisor.tick();
		assert.equal(supervisor.phase, 'awaiting-disk-space', 'no restart while the disk is still full');
		free = 2 * ENGINE_LOG_MIN_FREE_BYTES;
		killEngine(engine.pid);
		await engine.waitReap();
		await supervisor.tick();
		assert.equal(supervisor.phase, 'running');
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('[ENGINE-SUPERVISE-BACKOFF] eight failed restarts raise the dialog once and retries continue', async () => {
	const { supervisor, engine, health, seen } = await running('exit', {}, 'quit');
	try {
		killEngine(engine.pid);
		await engine.waitReap();
		await supervisor.tick(); // -> restarting
		for (let attempt = 1; attempt <= 7; attempt += 1) await supervisor.tick();
		assert.equal(seen.dialogs.length, 0, 'not told after seven failures');
		await supervisor.tick(); // eighth failure
		assert.ok(await waitFor(() => seen.quits.length === 1), 'the user is asked; choosing Quit quits');
		assert.equal(seen.dialogs.length, 1);
		assert.match(seen.dialogs[0] as string, new RegExp(`The engine exited with code ${KILLED.code}`));
		assert.match(seen.dialogs[0] as string, /8 restarts in a row failed\. Open DJ keeps retrying every 60 s\./);
		await supervisor.tick();
		assert.equal(seen.dialogs.length, 1, 'told once per failure streak, not every retry');
		assert.equal(supervisor.phase, 'restarting', 'still retrying behind the dialog');
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('[ENGINE-SUPERVISE-BACKOFF] the next attempt waits out the backoff delay', async () => {
	let now = 1_000_000;
	let spawns = 0;
	const dir = scratchDir('supervisor-backoff-wait');
	const dataDir = path.join(dir, 'data');
	const logPath = path.join(dataDir, 'logs/engine.log');
	const engine = spawnEngine(fakePayload(dir), dataDir, logPath, await freeLoopbackPort());
	await engine.waitUntilHealthy(10_000);
	const health = await ShellHealthServer.start(dataDir, () => '{}');
	const { surface, seen } = recordingSurface('quit');
	const supervisor = new EngineSupervisor(
		{ kind: 'spawned', engine },
		{ payload: path.join(dir, 'payload'), dataDir, logPath, productName: 'Open DJ' },
		health,
		surface,
		{
			...defaultDeps(makeLockProbe(PYTHON)),
			bootTimeoutMs: 5_000,
			spawn: (payload, d, l, port) => {
				spawns += 1;
				return spawnEngine(payload, d, l, port);
			}
		},
		() => now
	);
	try {
		killEngine(engine.pid);
		await engine.waitReap();
		await supervisor.tick(); // -> restarting, first attempt due in 1 s
		assert.equal(seen.states.at(-1)?.nextRetryAt, now + 1_000);
		assert.match(seen.titles.at(-1) ?? '', /engine restarting \(attempt 1 in 1 s\)/);
		now += 999;
		await supervisor.tick();
		assert.equal(spawns, 0, 'no attempt one millisecond early');
		now += 1;
		await supervisor.tick();
		assert.equal(spawns, 1);
		assert.equal(supervisor.phase, 'running');
		assert.equal(seen.states.at(-1)?.phase, 'running');
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('shutdown stops the supervised engine and its group', async () => {
	const { supervisor, engine, health } = await running();
	await supervisor.shutdown();
	await health.close();
	assert.ok(await waitFor(() => pidGone(engine.pid)));
	assert.equal(supervisor.current(), null);
});

// ----- liveness and quit during restart (EL-17-F10) ------------------------------
// fakePayload writes a POSIX `#!/bin/sh` launcher, so the tests that run it are POSIX-only.
const POSIX_LAUNCHER = process.platform === 'win32' && 'fakePayload launcher is a POSIX shell script';

// Pinned to the Tauri shell's UNRESPONSIVE_AFTER_MISSES. A literal, so that moving the constant cannot move the test with it.
test('a live engine that misses fewer than six health probes stays running', { skip: POSIX_LAUNCHER }, async () => {
	const { supervisor, health } = await running('healthy', { health: async () => ({ ok: false, version: null }) });
	try {
		for (let miss = 1; miss < 6; miss += 1) {
			await supervisor.tick();
			assert.equal(supervisor.phase, 'running', `still running after ${miss} missed probe(s)`);
		}
		await supervisor.tick();
		assert.equal(supervisor.phase, 'restarting');
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('a live engine that misses six probes is reported unresponsive in the death reason and the dialog', { skip: POSIX_LAUNCHER }, async () => {
	const logOffset = fs.statSync(shellLog).size;
	const { supervisor, engine, health, seen } = await running('healthy', { health: async () => ({ ok: false, version: null }) });
	try {
		for (let miss = 0; miss < 6; miss += 1) await supervisor.tick();
		assert.equal(supervisor.phase, 'restarting');
		const slice = fs.readFileSync(shellLog, 'utf8').slice(logOffset);
		assert.match(slice, /engine health check missed \(5\/6\) pid=\d+ port=\d+; pid alive, not restarting yet/);
		assert.match(slice, new RegExp(`engine-unresponsive\\(pid alive, 6 health checks missed\\) pid=\\d+ port=${engine.port}`));
		assert.doesNotMatch(slice, /engine-exited/);
		assert.equal(health.current().exit_code, null, 'shell health carries no invented exit code');
		await (supervisor as unknown as { showFatalDialog(): Promise<void> }).showFatalDialog();
		assert.match(seen.dialogs[0] as string, /^The engine stopped answering \(pid \d+, port \d+\)/);
		assert.doesNotMatch(seen.dialogs[0] as string, /exited with code/);
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('quitting after a death stops the restart before it spawns an engine', { skip: POSIX_LAUNCHER }, async () => {
	let spawns = 0;
	const { supervisor, engine, health } = await running('healthy', {
		spawn: (payload, dataDir, logPath, port) => {
			spawns += 1;
			return spawnEngine(payload, dataDir, logPath, port);
		}
	});
	await engine.shutdown();
	await supervisor.tick();
	assert.equal(supervisor.phase, 'restarting');
	await supervisor.shutdown();
	await supervisor.tick();
	assert.equal(spawns, 0);
	assert.notEqual(supervisor.phase, 'running');
	await health.close();
});

test('quitting from inside a restart, after its port is picked, spawns no engine', { skip: POSIX_LAUNCHER }, async () => {
	let spawns = 0;
	let current: EngineSupervisor | null = null;
	const { supervisor, engine, health } = await running('healthy', {
		freePort: async () => {
			// Not awaited: shutdown waits for the restart this call is part of.
			void current?.shutdown();
			return freeLoopbackPort();
		},
		spawn: (payload, dataDir, logPath, port) => {
			spawns += 1;
			return spawnEngine(payload, dataDir, logPath, port);
		}
	});
	current = supervisor;
	try {
		process.kill(engine.pid, 'SIGKILL');
		await engine.waitReap();
		await supervisor.tick();
		await supervisor.tick();
		assert.equal(spawns, 0);
		assert.notEqual(supervisor.phase, 'running');
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('quitting while a restart waits for health cancels the wait, not the boot timeout', { skip: POSIX_LAUNCHER }, async () => {
	const spawned: ReturnType<typeof spawnEngine>[] = [];
	const { supervisor, health } = await running('never-ready', {
		bootTimeoutMs: 60_000,
		spawn: (payload, dataDir, logPath, port) => {
			const engine = spawnEngine(payload, dataDir, logPath, port);
			spawned.push(engine);
			return engine;
		}
	});
	try {
		const restart = supervisor.requestRelaunch();
		assert.ok(await waitFor(() => spawned.length === 1), 'the restart spawned its engine');
		const quitStarted = Date.now();
		await supervisor.shutdown();
		await restart;
		assert.ok(Date.now() - quitStarted < 10_000, 'quit returned well before the 60 s boot timeout');
		assert.ok(await waitFor(() => pidGone(spawned[0]!.pid)), 'the engine the restart spawned is gone');
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('shutdown leaves an adopted engine running', async () => {
	const pid = process.pid;
	await shutdownSupervised({ kind: 'adopted', pid, host: '127.0.0.1', port: 9 });
	assert.ok(!pidGone(pid), 'adopted shutdown must not stop the holder pid');
});

test('adopt quit clears .engine.parent when it names this shell so parent_watch survives', async () => {
	const { spawn } = await import('node:child_process');
	const python = resolveRepoPython();
	const spawner = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 120_000)'], {
		detached: true,
		stdio: 'ignore'
	});
	const dir = scratchDir('parent-watch-rebind');
	const dataDir = path.join(dir, 'data');
	fs.mkdirSync(dataDir, { recursive: true });
	const spawnerPid = spawner.pid;
	assert.ok(spawnerPid !== undefined);
	spawner.unref();
	const child = spawn(
		python,
		[
			'-c',
			`import sys, time
from pathlib import Path
from apps.engine_core import parent_watch
parent_watch.start(Path(sys.argv[1]))
time.sleep(600)`,
			dataDir
		],
		{
			cwd: REPO_ROOT,
			env: { ...process.env, OPENDJ_PARENT_PID: String(spawnerPid) },
			stdio: 'ignore',
			detached: true
		}
	);
	const childPid = child.pid;
	assert.ok(childPid !== undefined);
	child.unref();
	try {
		fs.writeFileSync(path.join(dataDir, PARENT_FILE), `${process.pid}\n`);
		await shutdownSupervised({ kind: 'adopted', pid: 1, host: '127.0.0.1', port: 9 }, dataDir);
		assert.equal(fs.existsSync(path.join(dataDir, PARENT_FILE)), false);
		assert.ok(!pidGone(childPid), 'engine child survives after adopt shell rebinds parent watch');
		spawner.kill('SIGKILL');
		assert.ok(await waitFor(() => pidGone(childPid), 3_000), 'engine child exits when spawner parent dies');
	} finally {
		if (!pidGone(childPid)) process.kill(childPid, 'SIGKILL');
		if (!pidGone(spawnerPid)) spawner.kill('SIGKILL');
	}
});

test('quit during restart adopt abort clears .engine.parent after writeParentFile', () => {
	const dir = scratchDir('parent-watch-restart-adopt-abort');
	const dataDir = path.join(dir, 'data');
	fs.mkdirSync(dataDir, { recursive: true });
	writeParentFile(dataDir);
	releaseParentWatchOwnership(dataDir);
	assert.equal(fs.existsSync(path.join(dataDir, PARENT_FILE)), false);
});

test('releaseParentWatchOwnership is a no-op when the file names another shell', () => {
	const dir = scratchDir('parent-watch-noop');
	const dataDir = path.join(dir, 'data');
	fs.mkdirSync(dataDir, { recursive: true });
	const file = path.join(dataDir, PARENT_FILE);
	fs.writeFileSync(file, '424242\n');
	releaseParentWatchOwnership(dataDir);
	assert.equal(fs.readFileSync(file, 'utf8'), '424242\n');
});

test('adopt quit restores an earlier live adopter instead of falling back to a dead spawner', async () => {
	const { spawn } = await import('node:child_process');
	const python = resolveRepoPython();
	const spawner = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 120_000)'], {
		detached: true,
		stdio: 'ignore'
	});
	const dir = scratchDir('parent-watch-chain');
	const dataDir = path.join(dir, 'data');
	fs.mkdirSync(dataDir, { recursive: true });
	const spawnerPid = spawner.pid;
	assert.ok(spawnerPid !== undefined);
	spawner.unref();
	const earlierAdopter = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 120_000)'], {
		detached: true,
		stdio: 'ignore'
	});
	const earlierPid = earlierAdopter.pid;
	assert.ok(earlierPid !== undefined);
	earlierAdopter.unref();
	const child = spawn(
		python,
		[
			'-c',
			`import sys, time
from pathlib import Path
from apps.engine_core import parent_watch
parent_watch.start(Path(sys.argv[1]))
time.sleep(600)`,
			dataDir
		],
		{
			cwd: REPO_ROOT,
			env: { ...process.env, OPENDJ_PARENT_PID: String(spawnerPid) },
			stdio: 'ignore',
			detached: true
		}
	);
	const childPid = child.pid;
	assert.ok(childPid !== undefined);
	child.unref();
	try {
		fs.writeFileSync(path.join(dataDir, PARENT_FILE), `${earlierPid}\n`);
		writeParentFile(dataDir);
		assert.equal(readParentFilePid(dataDir), process.pid);
		await shutdownSupervised({ kind: 'adopted', pid: 1, host: '127.0.0.1', port: 9 }, dataDir);
		assert.equal(readParentFilePid(dataDir), earlierPid);
		assert.ok(!pidGone(childPid), 'engine child survives when parent_watch rebinds to earlier adopter');
		spawner.kill('SIGKILL');
		earlierAdopter.kill('SIGKILL');
		assert.ok(await waitFor(() => pidGone(childPid), 3_000), 'engine child exits when last adopter dies');
	} finally {
		if (!pidGone(childPid)) process.kill(childPid, 'SIGKILL');
		if (!pidGone(earlierPid)) earlierAdopter.kill('SIGKILL');
		if (!pidGone(spawnerPid)) spawner.kill('SIGKILL');
	}
});

test('restart release stops a hung adopted holder but quit shutdown does not', async () => {
	const { spawn } = await import('node:child_process');
	const { releaseSupervisedForRestart, shutdownSupervised } = await import('../src/supervisor');
	const child = spawn(process.execPath, ['-e', 'setTimeout(() => {}, 120_000)'], {
		detached: true,
		stdio: 'ignore'
	});
	const pid = child.pid;
	assert.ok(pid !== undefined && pid > 0);
	child.unref();
	try {
		const adopted = { kind: 'adopted' as const, pid, host: '127.0.0.1', port: 9 };
		await shutdownSupervised(adopted);
		assert.ok(!pidGone(pid), 'quit path must not stop adopted holder');
		await releaseSupervisedForRestart(adopted);
		assert.ok(await waitFor(() => pidGone(pid)), 'restart path must clear a hung adopted holder');
	} finally {
		if (!pidGone(pid)) process.kill(pid, 'SIGKILL');
	}
});

// ----- shell-health relaunch guard (ELECTRON-6880) --------------------------------
async function postShellRelaunch(port: number): Promise<void> {
	const response = await fetch(`http://127.0.0.1:${port}/api/v1/relaunch`, { method: 'POST' });
	assert.equal(response.status, 202);
}

function shellLogSince(offset: number): string {
	return fs.readFileSync(shellLog, 'utf8').slice(offset);
}

test('relaunchApplies in every post-death phase and never to a running engine', () => {
	for (const phase of [
		'dead',
		'fatal',
		'restarting',
		'awaiting-relaunch',
		'awaiting-disk-space'
	] satisfies SupervisorPhase[]) {
		assert.equal(relaunchApplies(phase), true, phase);
	}
	assert.equal(relaunchApplies('running'), false);
	assert.equal(relaunchApplies('reaping'), false);
});

test('a shell-health relaunch while the engine is healthy is consumed and ignored', { skip: POSIX_LAUNCHER }, async () => {
	const { supervisor, engine, health } = await running();
	const originalPid = engine.pid;
	const logOffset = fs.statSync(shellLog).size;
	try {
		supervisor.start(50);
		await postShellRelaunch(health.port);
		const settled = await waitFor(() => {
			const slice = shellLogSince(logOffset);
			if (slice.includes('relaunch request ignored: engine is running')) return true;
			const current = supervisor.current();
			return current !== null && current.kind === 'spawned' && current.engine.pid !== originalPid;
		}, 10_000);
		assert.ok(settled);
		assert.equal(supervisor.phase, 'running');
		const current = supervisor.current();
		assert.ok(current !== null && current.kind === 'spawned');
		assert.equal(current.engine.pid, originalPid);
		assert.ok(!pidGone(originalPid));
		const slice = shellLogSince(logOffset);
		assert.match(slice, /relaunch request ignored: engine is running/);
		assert.doesNotMatch(slice, /relaunch requested over shell health/);
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('a user relaunch after a failed restart shows restarting before the new engine is ready', { skip: POSIX_LAUNCHER }, async () => {
	const { supervisor, engine, health, seen } = await running('exit', { bootTimeoutMs: 60_000 });
	try {
		process.kill(engine.pid, 'SIGKILL');
		await engine.waitReap();
		await supervisor.tick();
		await supervisor.tick();
		assert.equal(supervisor.phase, 'restarting');
		const payloadRoot = path.dirname(supervisor.paths.payload);
		fs.rmSync(supervisor.paths.payload, { recursive: true });
		fakePayload(payloadRoot, 'never-ready');
		const restart = supervisor.requestRelaunch();
		assert.ok(
			await waitFor(() => seen.titles.some((title) => title.includes('engine restarting'))),
			'if relaunch is in flight the window title must say restarting, not stay on engine dead'
		);
		assert.equal(supervisor.phase, 'restarting');
		await supervisor.shutdown();
		await restart;
	} finally {
		await health.close();
	}
});

test('a shell-health relaunch during backoff starts a fresh engine now', { skip: POSIX_LAUNCHER }, async () => {
	// A one-hour backoff, so only the relaunch request can restart it inside the test.
	const { supervisor, engine, health, seen } = await running('exit', {
		bootTimeoutMs: 1_000,
		backoff: { ...RESTART_BACKOFF, initialMs: 1, maxMs: 3_600_000, factor: 3_600_000 }
	});
	const originalPid = engine.pid;
	const logOffset = fs.statSync(shellLog).size;
	try {
		process.kill(engine.pid, 'SIGKILL');
		await engine.waitReap();
		await supervisor.tick();
		await new Promise((resolve) => setTimeout(resolve, 5)); // past the 1 ms first delay
		await supervisor.tick();
		assert.equal(supervisor.phase, 'restarting');
		const payloadRoot = path.dirname(supervisor.paths.payload);
		fs.rmSync(supervisor.paths.payload, { recursive: true });
		fakePayload(payloadRoot, 'healthy');
		supervisor.start(50);
		await postShellRelaunch(health.port);
		const recovered = await waitFor(() => {
			if (supervisor.phase !== 'running') return false;
			const current = supervisor.current();
			return current !== null && current.kind === 'spawned' && current.engine.pid !== originalPid;
		}, 15_000);
		assert.ok(recovered);
		const current = supervisor.current();
		assert.ok(current !== null && current.kind === 'spawned');
		assert.notEqual(current.engine.pid, originalPid);
		const slice = shellLogSince(logOffset);
		assert.match(slice, /relaunch requested over shell health \(phase restarting\)/);
		assert.match(slice, /engine restarted after exit code/);
		assert.deepEqual(seen.origins, [supervisedOrigin(current)]);
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('[CRASH-16283] an engine death record carries the signal for the error sink', () => {
	assert.deepEqual(engineDeathRecord({ exitCode: -1, signal: 'SIGBUS', unresponsive: false }), {
		kind: 'engine-exit',
		reason: 'exit code -1',
		detail: 'engine-exited(signal SIGBUS)'
	});
	const hang = engineDeathRecord({ exitCode: null, signal: null, unresponsive: true });
	assert.equal(hang.kind, 'engine-hang');
	assert.match(hang.detail, /engine-unresponsive/, 'if a hang reads as an exit then triage chases a crash that never happened');
});

// ----- ENGINE-SUPERVISE-BACKOFF: the running loop brings a killed engine back ----------
test('[ENGINE-SUPERVISE-BACKOFF] kill -9 the engine under the running loop and it comes back answering health', { skip: POSIX_LAUNCHER }, async () => {
	const { supervisor, engine, health, seen } = await running('healthy', { backoff: { ...RESTART_BACKOFF, initialMs: 20 } });
	try {
		supervisor.start(25);
		assert.ok(await waitFor(() => seen.states.at(-1)?.phase === 'running'), 'publishes running first');
		process.kill(engine.pid, 'SIGKILL');
		const back = await waitFor(() => {
			const current = supervisor.current();
			return supervisor.phase === 'running' && current !== null && current.kind === 'spawned' && current.engine.pid !== engine.pid;
		}, 15_000);
		assert.ok(back, 'the engine came back without any user action');
		const current = supervisor.current();
		assert.ok(current !== null && current.kind === 'spawned');
		assert.equal((await engineHealthProbe(current.engine.port)).ok, true, 'the new engine answers /api/v1/health');
		const phases = seen.states.map((state) => state.phase);
		assert.ok(phases.indexOf('restarting') > 0 && phases.lastIndexOf('running') > phases.indexOf('restarting'), `restarting then running, got ${phases.join(',')}`);
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});

test('[ENGINE-SUPERVISE-BACKOFF] an engine that keeps failing to start is retried with growing delays until it starts', { skip: POSIX_LAUNCHER }, async () => {
	const logOffset = fs.statSync(shellLog).size;
	const { supervisor, engine, health, seen } = await running('exit', {
		bootTimeoutMs: 2_000,
		backoff: { ...RESTART_BACKOFF, initialMs: 10, maxMs: 40 }
	});
	try {
		supervisor.start(10);
		process.kill(engine.pid, 'SIGKILL');
		assert.ok(await waitFor(() => (seen.states.at(-1)?.failedAttempts ?? 0) >= 3, 15_000), 'three failed attempts');
		assert.equal(supervisor.phase, 'restarting', 'never parked in fatal');
		const slice = shellLogSince(logOffset);
		assert.match(slice, /engine restart failed 1 time\(s\) in a row; next attempt in 20 ms/);
		assert.match(slice, /engine restart failed 2 time\(s\) in a row; next attempt in 40 ms/);
		assert.match(slice, /engine restart failed 3 time\(s\) in a row; next attempt in 40 ms/, 'capped');
		const payloadRoot = path.dirname(supervisor.paths.payload);
		fs.rmSync(supervisor.paths.payload, { recursive: true });
		fakePayload(payloadRoot, 'healthy');
		assert.ok(await waitFor(() => supervisor.phase === 'running', 15_000), 'recovers on its own once the engine can start');
		assert.equal(seen.states.at(-1)?.phase, 'running');
		assert.equal(seen.states.at(-1)?.failedAttempts, 0);
	} finally {
		await supervisor.shutdown();
		await health.close();
	}
});
