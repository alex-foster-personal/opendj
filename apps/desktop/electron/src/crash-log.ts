// CRASH-16130: every crash the shell can see, as one JSON line in <data>/logs/crashes.jsonl.
//
// The engine log keeps free text; this file is the list an agent reads (GET
// /api/v1/crashes, `opendj crashes`) and the app offers on next launch. The
// engine appends its own unhandled exceptions to the same file. Nothing here
// leaves the machine.

import { randomBytes } from 'node:crypto';
import * as fs from 'node:fs';
import * as path from 'node:path';

import { logTail } from './shell-log';

export const CRASH_LOG_NAME = path.join('logs', 'crashes.jsonl');
export const CRASH_LOG_TAIL_LINES = 40;

export type CrashKind =
	| 'main-exception'
	| 'renderer-gone'
	| 'child-gone'
	| 'window-unresponsive'
	| 'engine-exit'
	| 'engine-hang'
	| 'engine-exception';

export interface CrashBuild {
	app_version: string | null;
	git_sha: string | null;
	git_branch: string | null;
}

export interface CrashRecord {
	schema: 1;
	id: string;
	at: string;
	source: 'shell' | 'engine';
	kind: CrashKind;
	reason: string;
	detail: string;
	build: CrashBuild | null;
	mode: string | null;
	log_tail: string[];
}

export interface CrashEvent {
	kind: CrashKind;
	reason: string;
	detail: string;
}

export interface CrashContext {
	now(): Date;
	build(): CrashBuild | null;
	mode(): string | null;
	logTail(): string[];
}

export function buildCrashRecord(event: CrashEvent, context: CrashContext): CrashRecord {
	return {
		schema: 1,
		id: randomBytes(8).toString('hex'),
		at: context.now().toISOString(),
		source: 'shell',
		kind: event.kind,
		reason: event.reason,
		detail: event.detail,
		build: context.build(),
		mode: context.mode(),
		log_tail: context.logTail()
	};
}

function _readJson(file: string): Record<string, unknown> | null {
	try {
		const value: unknown = JSON.parse(fs.readFileSync(file, 'utf8'));
		return value !== null && typeof value === 'object' ? (value as Record<string, unknown>) : null;
	} catch {
		return null;
	}
}

function _str(value: unknown): string | null {
	return typeof value === 'string' ? value : null;
}

/** The payload manifest's build identity; null when there is no payload (a dev run). */
export function readCrashBuild(payloadDir: string | null): CrashBuild | null {
	if (payloadDir === null) return null;
	const manifest = _readJson(path.join(payloadDir, 'manifest.json'));
	if (manifest === null) return null;
	const hotfixes = Array.isArray(manifest.hotfix) ? manifest.hotfix : [];
	const lastHotfix = hotfixes.at(-1) as Record<string, unknown> | undefined;
	return {
		app_version: _str(manifest.app_version),
		git_sha: _str(manifest.git_sha) ?? _str(lastHotfix?.head),
		git_branch: _str(manifest.git_branch)
	};
}

/** The app mode the operator was in, from the engine's ui-prefs file. */
export function readAppMode(dataDir: string): string | null {
	const prefs = _readJson(path.join(dataDir, 'state', 'ui-prefs.json'));
	const mode = prefs?.app_mode;
	return mode !== null && typeof mode === 'object' ? _str((mode as Record<string, unknown>).id) : null;
}

interface Installed {
	crashPath: string;
	context: CrashContext;
}

let installed: Installed | null = null;

export function installCrashLog(opts: { dataDir: string; engineLogPath: string; payloadDir: string | null }): void {
	const crashPath = path.join(opts.dataDir, CRASH_LOG_NAME);
	fs.mkdirSync(path.dirname(crashPath), { recursive: true });
	installed = {
		crashPath,
		context: {
			now: () => new Date(),
			build: () => readCrashBuild(opts.payloadDir),
			mode: () => readAppMode(opts.dataDir),
			logTail: () => {
				const tail = logTail(opts.engineLogPath, CRASH_LOG_TAIL_LINES);
				return tail === '' ? [] : tail.split('\n');
			}
		}
	};
}

/** Record one crash. Never throws: a crash path that throws loses the crash it reports. */
export function recordCrash(event: CrashEvent): void {
	if (installed === null) {
		process.stderr.write(`[crash-log not installed] ${event.kind}: ${event.reason}\n`);
		return;
	}
	try {
		const record = buildCrashRecord(event, installed.context);
		fs.appendFileSync(installed.crashPath, `${JSON.stringify(record)}\n`);
	} catch (error) {
		process.stderr.write(`[crash-log write failed] ${String(error)}: ${event.kind} ${event.reason}\n`);
	}
}

/** Test-only. */
export function resetCrashLogForTest(): void {
	installed = null;
}
